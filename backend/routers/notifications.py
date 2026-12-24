"""Notifications — polling + hardened SSE stream for real-time updates."""
import asyncio
import hashlib
import json
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from database.database import db
from deps.deps import get_current_user, validate_active_user
from services.auth_rate_limiter import enforce_rate_limit

router = APIRouter(prefix="/notifications", tags=["notifications"])

SSE_TICKET_TTL_SECONDS = 60


def _ticket_expiry_epoch(raw_expiry) -> float:
    """Converts a ticket expiresAt value (UTC datetime or legacy epoch int/float) to epoch seconds."""
    if isinstance(raw_expiry, datetime):
        dt = raw_expiry if raw_expiry.tzinfo is not None else raw_expiry.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(raw_expiry, (int, float)):
        return float(raw_expiry)
    return 0.0


@router.get("")
async def list_notifications(authorization: Optional[str] = Header(None), limit: int = 30):
    user = await get_current_user(authorization)
    items = await db.notifications.find(
        {"userId": user["id"]}, {"_id": 0}
    ).sort("createdAt", -1).to_list(int(limit))
    unread = await db.notifications.count_documents({"userId": user["id"], "read": False})
    return {"items": items, "unread": unread}


@router.post("/stream-ticket")
async def create_stream_ticket(request: Request, authorization: Optional[str] = Header(None)):
    """
    Issues a short-lived (60s), single-use, SHA-256-hashed SSE ticket so EventSource
    connections never place long-lived JWTs in URL query strings.
    """
    user = await get_current_user(authorization)
    enforce_rate_limit(
        request,
        endpoint="sse_ticket",
        identifier=user["id"],
        max_attempts=30,
        window_seconds=60,
    )

    now = int(time.time())
    expires_at_dt = datetime.fromtimestamp(now + SSE_TICKET_TTL_SECONDS, tz=timezone.utc)
    raw_ticket = secrets.token_urlsafe(32)
    ticket_hash = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()

    await db.sse_tickets.insert_one({
        "id": str(uuid.uuid4()),
        "ticketHash": ticket_hash,
        "userId": user["id"],
        "tokenVersion": user.get("token_version", 1),
        "expiresAt": expires_at_dt,
        "used": False,
        "createdAt": now,
    })

    return {"ticket": raw_ticket, "expiresIn": SSE_TICKET_TTL_SECONDS}


async def _authenticate_sse_request(
    ticket: Optional[str],
    token: Optional[str],
    authorization: Optional[str],
) -> tuple[dict, int]:
    """
    Authenticates an SSE connection via Authorization Bearer header or a single-use
    stream ticket. Explicitly rejects raw JWTs passed in the URL query string.
    """
    if token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Query-string JWT authentication is disabled. Use a stream ticket or Authorization header.",
        )

    if authorization:
        user = await get_current_user(authorization)
        return user, user.get("_token_version", user.get("token_version", 1))

    if not ticket or not ticket.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    now = int(time.time())
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    ticket_hash = hashlib.sha256(ticket.strip().encode("utf-8")).hexdigest()
    ticket_doc = await db.sse_tickets.find_one({"ticketHash": ticket_hash}, {"_id": 0})
    if not ticket_doc or ticket_doc.get("used", False) or _ticket_expiry_epoch(ticket_doc.get("expiresAt")) < now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired stream ticket.",
        )

    # Atomically consume single-use ticket (supports both BSON Date and legacy epoch int expiresAt)
    consume_res = await db.sse_tickets.update_one(
        {
            "ticketHash": ticket_hash,
            "used": False,
            "$or": [
                {"expiresAt": {"$gte": now_dt}},
                {"expiresAt": {"$gte": now}},
            ],
        },
        {"$set": {"used": True, "usedAt": now}},
    )
    if not consume_res or getattr(consume_res, "modified_count", 0) != 1:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Stream ticket has already been used.",
        )

    user = await db.users.find_one({"id": ticket_doc["userId"]}, {"_id": 0, "passwordHash": 0})
    token_v = ticket_doc.get("tokenVersion", 1)
    validate_active_user(user, token_v)
    return user, token_v


@router.get("/stream")
async def stream(
    ticket: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
):
    """SSE stream — authenticates via single-use ticket or Bearer header, enforcing active-account & token_version checks."""
    user, session_token_version = await _authenticate_sse_request(
        ticket=ticket,
        token=token,
        authorization=authorization,
    )
    uid = user["id"]

    async def generator():
        last_check = int(time.time()) - 1
        try:
            while True:
                # Re-verify account status and token_version so disabled/deleted accounts terminate immediately
                current = await db.users.find_one(
                    {"id": uid},
                    {"_id": 0, "id": 1, "disabled": 1, "deletionState": 1, "token_version": 1},
                )
                if (
                    not current
                    or current.get("disabled", False)
                    or current.get("deletionState") in ("pending", "deleted")
                    or current.get("token_version", 1) > session_token_version
                ):
                    break

                new = await db.notifications.find(
                    {"userId": uid, "createdAt": {"$gte": last_check}, "read": False},
                    {"_id": 0}
                ).sort("createdAt", -1).to_list(10)
                if new:
                    for item in new:
                        yield f"data: {json.dumps(item)}\n\n"
                last_check = int(time.time())
                await asyncio.sleep(4)
        except asyncio.CancelledError:
            pass

    return StreamingResponse(generator(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/read/{notif_id}")
async def mark_read(notif_id: str, authorization: Optional[str] = Header(None)):
    user = await get_current_user(authorization)
    res = await db.notifications.update_one(
        {"id": notif_id, "userId": user["id"]}, {"$set": {"read": True}}
    )
    if res.matched_count == 0:
        raise HTTPException(404, "Not found")
    return {"ok": True}


@router.post("/read-all")
async def mark_all_read(authorization: Optional[str] = Header(None)):
    user = await get_current_user(authorization)
    await db.notifications.update_many({"userId": user["id"], "read": False}, {"$set": {"read": True}})
    return {"ok": True}
