"""
backend/services/consent/consent_audit.py — Append-only parental consent audit trail.

Security & privacy design:
- Stores only structured identifiers, event type, status transition, versions,
  verification metadata, and server-controlled UTC epoch timestamp.
- Never stores raw names, emails, OTPs, auth tokens, transcripts, or government IDs.
- Exposes NO update or delete functions for historical audit events.
- Retention duration is pending legal counsel determination (see Section 11 of
  docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md); no indefinite retention policy is
  assumed or enforced here.
"""
import time
import uuid
import logging
from typing import Optional, List, Any

from models.v2_consent import (
    ConsentAuditAction,
    ConsentAuditEvent,
    ConsentPurpose,
    ConsentStatus,
    VerificationLevel,
    VerificationMethod,
)

logger = logging.getLogger("dyslexaid.consent.audit")


async def record_consent_audit_event(
    *,
    db_conn: Any,
    consent_id: str,
    student_id: str,
    parent_id: str,
    purpose: ConsentPurpose,
    event_type: ConsentAuditAction,
    actor_user_id: str,
    actor_role: str,
    previous_status: Optional[ConsentStatus],
    new_status: ConsentStatus,
    consent_version: str,
    policy_version: str,
    verification_level: VerificationLevel = "unverified",
    verification_method: VerificationMethod = "none",
    note: Optional[str] = None,
    timestamp: Optional[int] = None,
) -> ConsentAuditEvent:
    """Appends an immutable audit event to `db.consent_audit_logs`."""
    safe_role = actor_role if actor_role in ("student", "parent", "teacher", "system") else "system"
    event = ConsentAuditEvent(
        eventId=str(uuid.uuid4()),
        consentId=consent_id,
        studentId=student_id,
        parentId=parent_id,
        purpose=purpose,
        eventType=event_type,
        actorUserId=actor_user_id,
        actorRole=safe_role,
        previousStatus=previous_status,
        newStatus=new_status,
        consentVersion=consent_version,
        policyVersion=policy_version,
        verificationLevel=verification_level,
        verificationMethod=verification_method,
        note=(note[:200] if note else None),
        timestamp=int(timestamp if timestamp is not None else time.time()),
    )
    doc = event.model_dump() if hasattr(event, "model_dump") else event.dict()
    await db_conn.consent_audit_logs.insert_one(doc)
    logger.info(
        "Consent audit event=%s consentId=%s purpose=%s %s->%s actorRole=%s",
        event.eventType,
        consent_id,
        purpose,
        previous_status,
        new_status,
        safe_role,
    )
    return event


async def get_consent_audit_trail(
    *,
    db_conn: Any,
    consent_id: Optional[str] = None,
    student_id: Optional[str] = None,
    parent_id: Optional[str] = None,
    limit: int = 100,
) -> List[ConsentAuditEvent]:
    """Read-only retrieval of append-only consent audit events."""
    query: dict = {}
    if consent_id:
        query["consentId"] = consent_id
    if student_id:
        query["studentId"] = student_id
    if parent_id:
        query["parentId"] = parent_id
    if not query:
        return []

    bounded_limit = max(1, min(int(limit), 500))
    cursor = db_conn.consent_audit_logs.find(query, {"_id": 0}).sort("timestamp", -1)
    docs = await cursor.to_list(bounded_limit)
    return [ConsentAuditEvent(**d) for d in docs]
