"""
backend/services/consent/verification_service.py — Phase 2C Guardian Verification Service.

Implements cryptographically secure, purpose-bound, single-use Email OTP verification,
distinct teacher school-level attestation, and honest consent request delivery reporting.

Security & DPDP boundaries:
- Email OTP confirms mailbox control ONLY (`verificationLevel="email_verified"`,
  `legalGuardianVerified=False`). It does NOT establish legal guardianship.
- School attestation (`verificationLevel="school_attested"`, `legalGuardianVerified=False`)
  remains strictly distinct from verified legal guardian identity.
- OTPs are generated via CSPRNG (`secrets.randbelow`), stored ONLY as HMAC-SHA256
  digests bound to (challengeId, parentId, studentId, purpose), verified with
  `hmac.compare_digest`, and consumed atomically.
- OTPs, tokens, emails, and names are NEVER logged or returned in API responses.
"""
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from fastapi import HTTPException, status

import database.database as db_module
from deps.deps import get_jwt_secret
from models.v2_consent import (
    CURRENT_CONSENT_VERSION,
    CURRENT_POLICY_VERSION,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
    OTP_TTL_SECONDS,
    ConsentEvidenceRef,
    ConsentPublicView,
    VerificationChallengeCreateResponse,
    VerificationStatusResponse,
    get_purpose_definition,
)
from services.consent.consent_audit import record_consent_audit_event
from services.consent.consent_service import (
    _require_authenticated_actor,
    mark_consent_record_verified,
    validate_consent_ownership,
)
from services.email_service import EmailService

logger = logging.getLogger("dyslexaid.consent.verification")


def _get_db():
    return db_module.db


def _hash_otp(
    challenge_id: str,
    parent_id: str,
    student_id: str,
    purpose: str,
    otp: str,
) -> str:
    """Computes a context-bound HMAC-SHA256 digest of a 6-digit OTP."""
    key = get_jwt_secret().encode("utf-8")
    msg = f"{challenge_id}:{parent_id}:{student_id}:{purpose}:{otp.strip()}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def _expiry_epoch(raw_expiry: Any) -> float:
    """Normalizes UTC datetime or legacy numeric epoch expiresAt to epoch seconds."""
    if isinstance(raw_expiry, datetime):
        dt = raw_expiry if raw_expiry.tzinfo is not None else raw_expiry.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(raw_expiry, (int, float)):
        return float(raw_expiry)
    return 0.0


async def _find_active_challenge(d: Any, consent_id: str, parent_id: str) -> Optional[Dict[str, Any]]:
    cursor = d.consent_verification_challenges.find(
        {"consentId": consent_id, "parentId": parent_id, "status": "active"},
        {"_id": 0, "otpHash": 0},
    ).sort("createdAt", -1)
    docs = await cursor.to_list(1)
    return docs[0] if docs else None


async def notify_parent_consent_request(consent: ConsentPublicView) -> Dict[str, str]:
    """
    Attempts to notify the designated parent via the configured EmailService provider.
    Returns honest delivery status and records CONSENT_REQUEST_DELIVERY_REPORTED.
    """
    d = _get_db()
    parent = await d.users.find_one(
        {"id": consent.parentId, "role": "parent"},
        {"_id": 0, "email": 1},
    )
    if not parent or not (parent.get("email") or "").strip():
        delivery = {
            "status": "failed_not_configured",
            "message": "Parent account has no deliverable email address.",
        }
    else:
        defn = get_purpose_definition(consent.purpose)
        label = defn.label if defn else consent.purpose
        delivery = EmailService.send_consent_request_notification(
            to_email=parent["email"].strip(),
            purpose_label=label,
        )

    await record_consent_audit_event(
        db_conn=d,
        consent_id=consent.consentId,
        student_id=consent.studentId,
        parent_id=consent.parentId,
        purpose=consent.purpose,
        event_type="CONSENT_REQUEST_DELIVERY_REPORTED",
        actor_user_id="system",
        actor_role="system",
        previous_status=consent.status,
        new_status=consent.status,
        consent_version=consent.consentVersion,
        policy_version=consent.policyVersion,
        verification_level=consent.verificationLevel,
        verification_method=consent.verificationMethod,
        note=f"deliveryStatus={delivery['status']}",
        timestamp=int(time.time()),
    )
    return delivery


async def start_email_otp_challenge(
    actor_user: Dict[str, Any],
    consent_id: str,
) -> VerificationChallengeCreateResponse:
    """
    Initiates a CSPRNG 6-digit Email OTP verification challenge strictly bound to
    (consentId, parentId, studentId, purpose). Enforces ownership, resend cooldown,
    supersedes older active challenges, and reports honest email delivery status.
    """
    actor = _require_authenticated_actor(actor_user)
    if actor.get("role") != "parent":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the designated parent/guardian can initiate guardian verification.",
        )

    doc = await validate_consent_ownership(actor, consent_id, require_parent_owner=True)
    if doc["studentId"] == actor["id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-verification is not permitted.",
        )
    if doc.get("status") in ("denied", "withdrawn", "expired"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot verify a consent record in terminal status '{doc.get('status')}'.",
        )

    d = _get_db()
    now = int(time.time())
    parent_id = doc["parentId"]
    student_id = doc["studentId"]
    purpose = doc["purpose"]

    # Enforce per-(consentId, parentId) resend cooldown
    recent_cursor = d.consent_verification_challenges.find(
        {"consentId": doc["consentId"], "parentId": parent_id},
        {"_id": 0, "challengeId": 1, "createdAt": 1, "status": 1},
    ).sort("createdAt", -1)
    recent_docs = await recent_cursor.to_list(1)
    if recent_docs:
        last_ch = recent_docs[0]
        if last_ch.get("status") not in ("delivery_failed",):
            elapsed = now - int(last_ch.get("createdAt", 0))
            if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
                wait_s = OTP_RESEND_COOLDOWN_SECONDS - elapsed
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Please wait {wait_s} seconds before requesting another verification code.",
                )

    parent_user = await d.users.find_one(
        {"id": parent_id, "role": "parent"},
        {"_id": 0, "email": 1},
    )
    parent_email = (parent_user.get("email") or "").strip() if parent_user else ""
    if not parent_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No verified email address is available for guardian verification.",
        )

    # Supersede any prior active challenge for this consent & parent
    await d.consent_verification_challenges.update_many(
        {"consentId": doc["consentId"], "parentId": parent_id, "status": "active"},
        {"$set": {"status": "superseded", "updatedAt": now}},
    )

    challenge_id = str(uuid.uuid4())
    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    otp_hash = _hash_otp(challenge_id, parent_id, student_id, purpose, otp_code)
    expires_at_epoch = now + OTP_TTL_SECONDS
    expires_at_dt = datetime.fromtimestamp(expires_at_epoch, tz=timezone.utc)

    challenge_doc = {
        "challengeId": challenge_id,
        "consentId": doc["consentId"],
        "parentId": parent_id,
        "studentId": student_id,
        "purpose": purpose,
        "verificationMethod": "email_otp",
        "otpHash": otp_hash,
        "status": "active",
        "used": False,
        "attempts": 0,
        "maxAttempts": OTP_MAX_ATTEMPTS,
        "expiresAt": expires_at_dt,
        "createdAt": now,
        "updatedAt": now,
        "usedAt": None,
    }
    await d.consent_verification_challenges.insert_one(challenge_doc)

    defn = get_purpose_definition(purpose)
    purpose_label = defn.label if defn else purpose
    delivery = EmailService.send_guardian_otp_email(
        to_email=parent_email,
        otp_code=otp_code,
        purpose_label=purpose_label,
        expires_minutes=OTP_TTL_SECONDS // 60,
    )
    del otp_code  # Drop raw OTP reference promptly

    delivery_status = delivery["status"]
    delivery_message = delivery["message"]

    if delivery_status in ("failed_not_configured", "failed_smtp"):
        await d.consent_verification_challenges.update_one(
            {"challengeId": challenge_id},
            {"$set": {"status": "delivery_failed", "updatedAt": now}},
        )
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=student_id,
            parent_id=parent_id,
            purpose=purpose,
            event_type="VERIFICATION_CHALLENGE_DELIVERY_FAILED",
            actor_user_id=actor["id"],
            actor_role="parent",
            previous_status=doc.get("status"),
            new_status=doc.get("status"),
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method="email_otp",
            note=f"deliveryStatus={delivery_status}",
            timestamp=now,
        )
    else:
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=student_id,
            parent_id=parent_id,
            purpose=purpose,
            event_type="VERIFICATION_CHALLENGE_CREATED",
            actor_user_id=actor["id"],
            actor_role="parent",
            previous_status=doc.get("status"),
            new_status=doc.get("status"),
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method="email_otp",
            note=f"challengeId={challenge_id};deliveryStatus={delivery_status}",
            timestamp=now,
        )

    return VerificationChallengeCreateResponse(
        challengeId=challenge_id,
        consentId=doc["consentId"],
        verificationMethod="email_otp",
        expiresAt=expires_at_epoch,
        cooldownSeconds=OTP_RESEND_COOLDOWN_SECONDS,
        maxAttempts=OTP_MAX_ATTEMPTS,
        deliveryStatus=delivery_status,
        deliveryMessage=delivery_message,
        legalGuardianVerified=False,
    )


async def confirm_email_otp_challenge(
    actor_user: Dict[str, Any],
    consent_id: str,
    challenge_id: str,
    otp: str,
) -> VerificationStatusResponse:
    """
    Atomically verifies and consumes a single-use Email OTP challenge bound strictly
    to (consentId, parentId, studentId, purpose).
    Updates verificationLevel='email_verified' while keeping legalGuardianVerified=False.
    Never grants consent automatically.
    """
    actor = _require_authenticated_actor(actor_user)
    if actor.get("role") != "parent":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the designated parent/guardian can confirm guardian verification.",
        )

    doc = await validate_consent_ownership(actor, consent_id, require_parent_owner=True)
    if doc["studentId"] == actor["id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-verification is not permitted.",
        )

    d = _get_db()
    now = int(time.time())
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)

    challenge = await d.consent_verification_challenges.find_one(
        {"challengeId": challenge_id.strip()},
        {"_id": 0},
    )
    if not challenge:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Verification challenge not found.",
        )

    # Strict context binding check: consent, guardian, student, and purpose MUST match
    if (
        challenge.get("consentId") != doc["consentId"]
        or challenge.get("parentId") != actor["id"]
        or challenge.get("studentId") != doc["studentId"]
        or challenge.get("purpose") != doc["purpose"]
    ):
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=doc["studentId"],
            parent_id=doc["parentId"],
            purpose=doc["purpose"],
            event_type="VERIFICATION_FAILED",
            actor_user_id=actor["id"],
            actor_role="parent",
            previous_status=doc.get("status"),
            new_status=doc.get("status"),
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method="email_otp",
            note="Context binding mismatch on verification challenge.",
            timestamp=now,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verification challenge does not match this consent request.",
        )

    ch_status = challenge.get("status")
    attempts = int(challenge.get("attempts", 0))
    max_attempts = int(challenge.get("maxAttempts", OTP_MAX_ATTEMPTS))

    if ch_status == "locked" or attempts >= max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Verification challenge is locked due to excessive failed attempts. Request a new code.",
        )

    if ch_status == "verified" or challenge.get("used", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has already been used.",
        )

    if ch_status != "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification challenge is no longer active.",
        )

    if _expiry_epoch(challenge.get("expiresAt")) < now:
        await d.consent_verification_challenges.update_one(
            {"challengeId": challenge["challengeId"], "status": "active"},
            {"$set": {"status": "expired", "updatedAt": now}},
        )
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=doc["studentId"],
            parent_id=doc["parentId"],
            purpose=doc["purpose"],
            event_type="VERIFICATION_EXPIRED",
            actor_user_id="system",
            actor_role="system",
            previous_status=doc.get("status"),
            new_status=doc.get("status"),
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method="email_otp",
            note=f"challengeId={challenge['challengeId']}",
            timestamp=now,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has expired. Please request a new code.",
        )

    expected_hash = challenge.get("otpHash", "")
    provided_hash = _hash_otp(
        challenge["challengeId"],
        doc["parentId"],
        doc["studentId"],
        doc["purpose"],
        otp,
    )

    if not hmac.compare_digest(expected_hash, provided_hash):
        new_attempts = attempts + 1
        lock_now = new_attempts >= max_attempts
        await d.consent_verification_challenges.update_one(
            {"challengeId": challenge["challengeId"], "status": "active", "used": False},
            {
                "$inc": {"attempts": 1},
                "$set": {
                    "updatedAt": now,
                    **({"status": "locked"} if lock_now else {}),
                },
            },
        )
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=doc["studentId"],
            parent_id=doc["parentId"],
            purpose=doc["purpose"],
            event_type="VERIFICATION_LOCKED" if lock_now else "VERIFICATION_FAILED",
            actor_user_id=actor["id"],
            actor_role="parent",
            previous_status=doc.get("status"),
            new_status=doc.get("status"),
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method="email_otp",
            note=f"challengeId={challenge['challengeId']};attempts={new_attempts}",
            timestamp=now,
        )
        if lock_now:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many incorrect verification attempts. Challenge locked; request a new code.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code.",
        )

    # Atomic single-use consumption (prevents concurrent replay)
    consume_res = await d.consent_verification_challenges.update_one(
        {
            "challengeId": challenge["challengeId"],
            "consentId": doc["consentId"],
            "parentId": actor["id"],
            "studentId": doc["studentId"],
            "purpose": doc["purpose"],
            "status": "active",
            "used": False,
            "attempts": {"$lt": max_attempts},
            "$or": [
                {"expiresAt": {"$gte": now_dt}},
                {"expiresAt": {"$gte": now}},
            ],
        },
        {"$set": {"status": "verified", "used": True, "usedAt": now, "updatedAt": now}},
    )
    if not consume_res or getattr(consume_res, "modified_count", 0) != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Verification code has already been consumed or expired.",
        )

    # Trusted system hook updates verificationLevel='email_verified' (legalGuardianVerified remains False)
    updated_view = await mark_consent_record_verified(
        {"id": "system-email-otp", "role": "system", "disabled": False},
        doc["consentId"],
        verification_level="email_verified",
        verification_method="email_otp",
        evidence_ref=ConsentEvidenceRef(
            provider="email_otp",
            tokenHash=expected_hash,
            attestationRef=challenge["challengeId"],
            verifiedAt=now,
        ),
    )

    await record_consent_audit_event(
        db_conn=d,
        consent_id=doc["consentId"],
        student_id=doc["studentId"],
        parent_id=doc["parentId"],
        purpose=doc["purpose"],
        event_type="VERIFICATION_SUCCEEDED",
        actor_user_id=actor["id"],
        actor_role="parent",
        previous_status=doc.get("status"),
        new_status=doc.get("status"),
        consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
        policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
        verification_level=updated_view.verificationLevel,
        verification_method=updated_view.verificationMethod,
        note=f"challengeId={challenge['challengeId']};legalGuardianVerified=False",
        timestamp=now,
    )

    return VerificationStatusResponse(
        consentId=updated_view.consentId,
        studentId=updated_view.studentId,
        parentId=updated_view.parentId,
        purpose=updated_view.purpose,
        consentStatus=updated_view.status,
        verificationStatus=updated_view.verificationStatus,
        verificationLevel=updated_view.verificationLevel,
        verificationMethod=updated_view.verificationMethod,
        legalGuardianVerified=updated_view.legalGuardianVerified,
    )


async def record_school_attestation(
    actor_user: Dict[str, Any],
    consent_id: str,
    attestation_ref: str,
    note: Optional[str] = None,
) -> VerificationStatusResponse:
    """
    Allows an enrolled classroom teacher to record school-level attestation ONLY.
    Distinct from legal guardian identity verification (`legalGuardianVerified=False`)
    and NEVER grants parental consent.
    """
    actor = _require_authenticated_actor(actor_user)
    if actor.get("role") != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teacher role required for school attestation.",
        )

    now = int(time.time())
    updated_view = await mark_consent_record_verified(
        actor,
        consent_id,
        verification_level="school_attested",
        verification_method="school_verified_guardian",
        evidence_ref=ConsentEvidenceRef(
            provider="school_register",
            attestationRef=attestation_ref.strip()[:128],
            verifiedAt=now,
        ),
    )
    return VerificationStatusResponse(
        consentId=updated_view.consentId,
        studentId=updated_view.studentId,
        parentId=updated_view.parentId,
        purpose=updated_view.purpose,
        consentStatus=updated_view.status,
        verificationStatus=updated_view.verificationStatus,
        verificationLevel=updated_view.verificationLevel,
        verificationMethod=updated_view.verificationMethod,
        legalGuardianVerified=updated_view.legalGuardianVerified,
    )


async def get_verification_status(
    actor_user: Dict[str, Any],
    consent_id: str,
) -> VerificationStatusResponse:
    """Returns safe verification status and active challenge metadata for authorized callers."""
    doc = await validate_consent_ownership(actor_user, consent_id, require_parent_owner=False)
    d = _get_db()
    now = int(time.time())
    active_ch = await _find_active_challenge(d, doc["consentId"], doc["parentId"])

    ch_id = None
    ch_exp = None
    ch_rem = None
    if active_ch:
        exp_epoch = int(_expiry_epoch(active_ch.get("expiresAt")))
        if exp_epoch >= now:
            ch_id = active_ch.get("challengeId")
            ch_exp = exp_epoch
            ch_rem = max(0, int(active_ch.get("maxAttempts", OTP_MAX_ATTEMPTS)) - int(active_ch.get("attempts", 0)))

    return VerificationStatusResponse(
        consentId=doc["consentId"],
        studentId=doc["studentId"],
        parentId=doc["parentId"],
        purpose=doc["purpose"],
        consentStatus=doc["status"],
        verificationStatus=doc.get("verificationStatus", "unverified"),
        verificationLevel=doc.get("verificationLevel", "unverified"),
        verificationMethod=doc.get("verificationMethod", "none"),
        legalGuardianVerified=bool(doc.get("legalGuardianVerified", False)),
        activeChallengeId=ch_id,
        activeChallengeExpiresAt=ch_exp,
        activeChallengeAttemptsRemaining=ch_rem,
    )
