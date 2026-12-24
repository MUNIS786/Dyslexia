"""
backend/services/consent/consent_service.py — Phase 2B Parental Consent Service Foundation.

Controlled backend operations for:
1. Creating a pending consent request (versioned, duplicate-safe, audited).
2. Retrieving consent records for an authorized student.
3. Retrieving consent history for an authorized parent.
4. Validating consent record ownership (cross-tenant & cross-role safe).
5. Checking whether active, unexpired consent exists for a (studentId, purpose).
6. Recording a controlled consent decision (granted / denied / withdrawn).
7. Marking a consent record verified (for future Phase 2C/2D verification workflows).

Critical boundaries:
- `parent_links` dashboard visibility is NOT consent and NOT verified legal guardianship.
- Never accepts arbitrary status updates from request bodies.
- Uses server-controlled UTC timestamps and atomic conditional updates.
- Preserves immutable historical records; terminal decisions cannot be overwritten.
- Does NOT log raw tokens, emails, names, or sensitive consent evidence.
"""
import time
import uuid
import logging
from typing import Optional, List, Dict, Any
from fastapi import HTTPException, status
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

import database.database as db_module
from models.v2_consent import (
    ACTIVE_CONSENT_STATUSES,
    ALLOWED_CONSENT_TRANSITIONS,
    CURRENT_CONSENT_VERSION,
    CURRENT_POLICY_VERSION,
    DEFAULT_PENDING_EXPIRY_SECONDS,
    ConsentDecisionInput,
    ConsentEvidenceRef,
    ConsentPublicEvidence,
    ConsentPublicView,
    ConsentPurpose,
    ConsentRecord,
    ConsentRequestCreate,
    ConsentValidityCheck,
    VerificationLevel,
    VerificationMethod,
    get_purpose_definition,
)
from services.consent.consent_audit import record_consent_audit_event

logger = logging.getLogger("dyslexaid.consent.service")


# ─── Internal Helpers ────────────────────────────────────────────────────────

def _get_db():
    return db_module.db


def _require_authenticated_actor(actor_user: Optional[dict]) -> Dict[str, Any]:
    """Ensures actor_user is present, active, and not in account deletion."""
    if not isinstance(actor_user, dict) or not actor_user.get("id"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required for consent operations.",
        )
    if actor_user.get("disabled", False) or actor_user.get("deletionState") in ("pending", "deleted"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account disabled.",
        )
    return actor_user


def _validate_purpose(purpose: str) -> str:
    """Validates purpose strictly against the controlled purpose registry."""
    defn = get_purpose_definition(purpose)
    if not defn:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unregistered consent purpose.",
        )
    return defn.purposeId


def _to_public_view(doc: Dict[str, Any]) -> ConsentPublicView:
    """Strips internal fields (e.g., evidenceRef.tokenHash) before returning to callers."""
    ev_raw = doc.get("evidenceRef")
    public_ev = None
    if isinstance(ev_raw, dict):
        public_ev = ConsentPublicEvidence(
            provider=ev_raw.get("provider"),
            hasAttestationRef=bool(ev_raw.get("attestationRef")),
            verifiedAt=ev_raw.get("verifiedAt"),
        )
    return ConsentPublicView(
        consentId=doc["consentId"],
        studentId=doc["studentId"],
        parentId=doc["parentId"],
        relationship=doc.get("relationship", "parent"),
        purpose=doc["purpose"],
        status=doc["status"],
        consentVersion=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
        policyVersion=doc.get("policyVersion", CURRENT_POLICY_VERSION),
        recordVersion=int(doc.get("recordVersion", 1)),
        previousConsentId=doc.get("previousConsentId"),
        verificationStatus=doc.get("verificationStatus", "unverified"),
        verificationLevel=doc.get("verificationLevel", "unverified"),
        verificationMethod=doc.get("verificationMethod", "none"),
        legalGuardianVerified=bool(doc.get("legalGuardianVerified", False)),
        evidence=public_ev,
        collectionMethod=doc.get("collectionMethod", "api_service"),
        declarationAccepted=bool(doc.get("declarationAccepted", False)),
        noticeLanguage=doc.get("noticeLanguage", "en"),
        requestedAt=int(doc.get("requestedAt", doc.get("createdAt", 0))),
        consentedAt=doc.get("consentedAt"),
        deniedAt=doc.get("deniedAt"),
        withdrawnAt=doc.get("withdrawnAt"),
        expiresAt=doc.get("expiresAt"),
        createdAt=int(doc.get("createdAt", 0)),
        updatedAt=int(doc.get("updatedAt", 0)),
    )


async def _has_active_parent_link(d: Any, parent_id: str, student_id: str) -> bool:
    """Checks whether an active dashboard link exists (does NOT imply consent or legal guardianship)."""
    link = await d.parent_links.find_one(
        {"parentId": parent_id, "studentId": student_id, "status": "active"},
        {"_id": 0, "id": 1},
    )
    return bool(link)


async def _is_classroom_teacher(d: Any, teacher_user: Dict[str, Any], student_id: str) -> bool:
    """Verifies teacher has a non-empty classroomCode matching the student's classroomJoined."""
    if teacher_user.get("role") != "teacher":
        return False
    teacher_code = teacher_user.get("classroomCode")
    if not teacher_code:
        return False
    student = await d.users.find_one(
        {"id": student_id, "role": "student"},
        {"_id": 0, "id": 1, "classroomJoined": 1},
    )
    return bool(student and student.get("classroomJoined") == teacher_code)


async def _expire_record_if_needed(d: Any, doc: Dict[str, Any], now: int) -> Dict[str, Any]:
    """
    Lazily transitions an expired pending or time-bound granted record to 'expired'
    using an atomic conditional update and records a CONSENT_EXPIRED audit event.
    """
    current_status = doc.get("status")
    expires_at = doc.get("expiresAt")
    if current_status not in ACTIVE_CONSENT_STATUSES or expires_at is None or int(expires_at) >= now:
        return doc

    res = await d.parental_consents.update_one(
        {
            "consentId": doc["consentId"],
            "status": current_status,
            "expiresAt": {"$lt": now},
        },
        {"$set": {"status": "expired", "updatedAt": now}},
    )
    if res and getattr(res, "modified_count", 0) == 1:
        updated = dict(doc)
        updated["status"] = "expired"
        updated["updatedAt"] = now
        await record_consent_audit_event(
            db_conn=d,
            consent_id=doc["consentId"],
            student_id=doc["studentId"],
            parent_id=doc["parentId"],
            purpose=doc["purpose"],
            event_type="CONSENT_EXPIRED",
            actor_user_id="system",
            actor_role="system",
            previous_status=current_status,
            new_status="expired",
            consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
            policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
            verification_level=doc.get("verificationLevel", "unverified"),
            verification_method=doc.get("verificationMethod", "none"),
            note="Record expired based on server timestamp.",
            timestamp=now,
        )
        return updated
    return doc


# ─── 1. Create Pending Consent Request ───────────────────────────────────────

async def create_pending_consent_request(
    actor_user: Dict[str, Any],
    payload: Any,
    *,
    source: str = "backend_service",
) -> ConsentPublicView:
    """
    Creates a new versioned pending consent request for a specific
    (studentId, parentId, purpose) tuple. Prevents duplicates and mass assignment.
    """
    actor = _require_authenticated_actor(actor_user)
    d = _get_db()

    # Enforce strict schema validation (extra="forbid" blocks mass assignment)
    if isinstance(payload, ConsentRequestCreate):
        req = payload
    else:
        try:
            req = ConsentRequestCreate(**payload)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid consent request payload: {exc.errors()[0].get('msg', 'validation failed')}",
            )

    purpose = _validate_purpose(req.purpose)
    defn = get_purpose_definition(purpose)
    actor_id = actor["id"]
    actor_role = actor.get("role", "student")

    if actor_role not in defn.canBeRequestedBy:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role is not authorized to request consent for this purpose.",
        )

    # Prevent self-consent / identical principal and guardian
    if req.studentId == req.parentId:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student and parent/guardian accounts must be distinct.",
        )

    # Caller authorization: actor must be the target student, target parent, or enrolled classroom teacher
    if actor_role == "student" and actor_id != req.studentId:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students can only create consent requests for their own account.",
        )
    if actor_role == "parent" and actor_id != req.parentId:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parents can only create consent requests under their own account.",
        )
    if actor_role == "teacher" and not await _is_classroom_teacher(d, actor, req.studentId):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teachers can only initiate consent requests for students in their assigned classroom.",
        )

    # Verify target student and parent accounts exist with expected roles
    student = await d.users.find_one(
        {"id": req.studentId, "role": "student"},
        {"_id": 0, "id": 1, "email": 1},
    )
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target student account not found.",
        )

    parent = await d.users.find_one(
        {"id": req.parentId, "role": "parent"},
        {"_id": 0, "id": 1, "email": 1},
    )
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target parent/guardian account not found.",
        )

    # Reject matching emails between student and parent
    s_email = (student.get("email") or "").strip().lower()
    p_email = (parent.get("email") or "").strip().lower()
    if s_email and p_email and s_email == p_email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parent/guardian email cannot match the student email address.",
        )

    # Note: Parents initiating requests must be linked to the student already (teacher/student may initiate pre-link)
    if actor_role == "parent" and not await _has_active_parent_link(d, req.parentId, req.studentId):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to initiate consent for an unlinked learner.",
        )

    now = int(time.time())

    # Lazily expire any stale active record before checking for duplicates
    existing_active = await d.parental_consents.find_one(
        {
            "studentId": req.studentId,
            "parentId": req.parentId,
            "purpose": purpose,
            "status": {"$in": list(ACTIVE_CONSENT_STATUSES)},
        },
        {"_id": 0},
    )
    if existing_active:
        existing_active = await _expire_record_if_needed(d, existing_active, now)
        if existing_active.get("status") in ACTIVE_CONSENT_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active or pending consent record already exists for this student, parent, and purpose.",
            )

    # Determine next immutable recordVersion and previousConsentId link
    latest_cursor = d.parental_consents.find(
        {"studentId": req.studentId, "parentId": req.parentId, "purpose": purpose},
        {"_id": 0, "consentId": 1, "recordVersion": 1},
    ).sort("recordVersion", -1)
    prior_docs = await latest_cursor.to_list(1)
    prev_doc = prior_docs[0] if prior_docs else None
    next_version = int(prev_doc.get("recordVersion", 0)) + 1 if prev_doc else 1
    previous_id = prev_doc.get("consentId") if prev_doc else None

    ttl_seconds = req.expiresInSeconds if req.expiresInSeconds is not None else DEFAULT_PENDING_EXPIRY_SECONDS
    record = ConsentRecord(
        consentId=str(uuid.uuid4()),
        studentId=req.studentId,
        parentId=req.parentId,
        relationship=req.relationship,
        purpose=purpose,
        status="pending",
        consentVersion=req.consentVersion,
        policyVersion=req.policyVersion,
        recordVersion=next_version,
        previousConsentId=previous_id,
        verificationStatus="unverified",
        verificationLevel="unverified",
        verificationMethod="none",
        legalGuardianVerified=False,
        evidenceRef=None,
        collectionMethod=req.collectionMethod,
        source=source[:64],
        declarationAccepted=False,
        declarationTextHash=None,
        noticeLanguage=req.noticeLanguage,
        requestedByUserId=actor_id,
        requestedByRole=actor_role,
        requestedAt=now,
        expiresAt=now + int(ttl_seconds),
        createdAt=now,
        updatedAt=now,
    )
    doc = record.model_dump() if hasattr(record, "model_dump") else record.dict()

    try:
        await d.parental_consents.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active or pending consent record already exists for this student, parent, and purpose.",
        )

    await record_consent_audit_event(
        db_conn=d,
        consent_id=record.consentId,
        student_id=record.studentId,
        parent_id=record.parentId,
        purpose=record.purpose,
        event_type="CONSENT_REQUEST_CREATED",
        actor_user_id=actor_id,
        actor_role=actor_role,
        previous_status=None,
        new_status="pending",
        consent_version=record.consentVersion,
        policy_version=record.policyVersion,
        verification_level=record.verificationLevel,
        verification_method=record.verificationMethod,
        note=f"Created consent record v{next_version}.",
        timestamp=now,
    )

    return _to_public_view(doc)


# ─── 2. Ownership Validation ─────────────────────────────────────────────────

async def validate_consent_ownership(
    actor_user: Dict[str, Any],
    consent_id: str,
    *,
    require_parent_owner: bool = False,
) -> Dict[str, Any]:
    """
    Fetches a consent record by ID and strictly verifies caller ownership.
    Returns the internal document dict when authorized; raises 401/403/404 otherwise.
    """
    actor = _require_authenticated_actor(actor_user)
    if not consent_id or not isinstance(consent_id, str) or not consent_id.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid consent identifier.",
        )

    d = _get_db()
    doc = await d.parental_consents.find_one({"consentId": consent_id.strip()}, {"_id": 0})
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Consent record not found.",
        )

    actor_id = actor["id"]
    actor_role = actor.get("role", "student")

    if require_parent_owner:
        if actor_role == "parent" and doc.get("parentId") == actor_id:
            return doc
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the designated parent/guardian can perform this consent action.",
        )

    if actor_role == "parent" and doc.get("parentId") == actor_id:
        return doc
    if actor_role == "student" and doc.get("studentId") == actor_id:
        return doc
    if actor_role == "teacher" and await _is_classroom_teacher(d, actor, doc["studentId"]):
        return doc

    logger.warning(
        "Unauthorized consent access attempt: actorRole=%s consentId=%s",
        actor_role,
        consent_id,
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You are not authorized to access this consent record.",
    )


# ─── 3. Retrieve Consent Records for Student & Parent ────────────────────────

async def get_student_consent_records(
    actor_user: Dict[str, Any],
    student_id: str,
    *,
    purpose: Optional[str] = None,
    include_history: bool = True,
    limit: int = 100,
) -> List[ConsentPublicView]:
    """
    Retrieves consent records for a target student after verifying authorization:
    - Student may read only their own records.
    - Parent may read only records belonging to parentId == actor.id for a linked child.
    - Teacher may read records only for students enrolled in their assigned classroom.
    """
    actor = _require_authenticated_actor(actor_user)
    d = _get_db()

    actor_id = actor["id"]
    actor_role = actor.get("role", "student")
    query: Dict[str, Any] = {"studentId": student_id}

    if actor_role == "student":
        if actor_id != student_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Students can only view their own consent records.",
            )
    elif actor_role == "parent":
        if not await _has_active_parent_link(d, actor_id, student_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to view consent records for this learner.",
            )
        query["parentId"] = actor_id
    elif actor_role == "teacher":
        if not await _is_classroom_teacher(d, actor, student_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Student is not enrolled in your assigned classroom.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Role not authorized to view consent records.",
        )

    if purpose is not None:
        query["purpose"] = _validate_purpose(purpose)
    if not include_history:
        query["status"] = {"$in": list(ACTIVE_CONSENT_STATUSES)}

    bounded_limit = max(1, min(int(limit), 200))
    now = int(time.time())
    cursor = d.parental_consents.find(query, {"_id": 0}).sort("createdAt", -1)
    docs = await cursor.to_list(bounded_limit)

    views: List[ConsentPublicView] = []
    for doc in docs:
        doc = await _expire_record_if_needed(d, doc, now)
        if not include_history and doc.get("status") not in ACTIVE_CONSENT_STATUSES:
            continue
        views.append(_to_public_view(doc))
    return views


async def get_parent_consent_history(
    actor_user: Dict[str, Any],
    *,
    student_id: Optional[str] = None,
    purpose: Optional[str] = None,
    limit: int = 100,
) -> List[ConsentPublicView]:
    """
    Retrieves consent history strictly scoped to the authenticated parent (`parentId == actor.id`).
    """
    actor = _require_authenticated_actor(actor_user)
    if actor.get("role") != "parent":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parent role required to access parent consent history.",
        )

    d = _get_db()
    parent_id = actor["id"]
    query: Dict[str, Any] = {"parentId": parent_id}

    if student_id:
        query["studentId"] = student_id
    if purpose is not None:
        query["purpose"] = _validate_purpose(purpose)

    bounded_limit = max(1, min(int(limit), 200))
    now = int(time.time())
    cursor = d.parental_consents.find(query, {"_id": 0}).sort("createdAt", -1)
    docs = await cursor.to_list(bounded_limit)

    results: List[ConsentPublicView] = []
    for doc in docs:
        doc = await _expire_record_if_needed(d, doc, now)
        results.append(_to_public_view(doc))
    return results


# ─── 4. Check Active & Valid Consent ─────────────────────────────────────────

async def is_consent_active_and_valid(
    student_id: str,
    purpose: str,
    *,
    parent_id: Optional[str] = None,
    min_consent_version: Optional[str] = None,
) -> ConsentValidityCheck:
    """
    Evaluates whether a valid, unexpired 'granted' consent record exists for
    (studentId, purpose). Does NOT enforce blocking by itself — Phase 2C will
    wire this check into centralized route guards.
    """
    validated_purpose = _validate_purpose(purpose)
    d = _get_db()
    now = int(time.time())

    query: Dict[str, Any] = {"studentId": student_id, "purpose": validated_purpose}
    if parent_id:
        query["parentId"] = parent_id

    cursor = d.parental_consents.find(query, {"_id": 0}).sort("createdAt", -1)
    docs = await cursor.to_list(20)

    if not docs:
        return ConsentValidityCheck(
            studentId=student_id,
            purpose=validated_purpose,
            valid=False,
            status=None,
            reason="No consent record exists for this student and purpose.",
        )

    latest_status = None
    for doc in docs:
        doc = await _expire_record_if_needed(d, doc, now)
        if latest_status is None:
            latest_status = doc.get("status")
        if doc.get("status") == "granted":
            if min_consent_version and doc.get("consentVersion") != min_consent_version:
                return ConsentValidityCheck(
                    studentId=student_id,
                    purpose=validated_purpose,
                    valid=False,
                    status="granted",
                    consentId=doc["consentId"],
                    parentId=doc["parentId"],
                    consentVersion=doc.get("consentVersion"),
                    policyVersion=doc.get("policyVersion"),
                    verificationLevel=doc.get("verificationLevel"),
                    legalGuardianVerified=bool(doc.get("legalGuardianVerified", False)),
                    reason="Granted consent version does not match required version.",
                )
            return ConsentValidityCheck(
                studentId=student_id,
                purpose=validated_purpose,
                valid=True,
                status="granted",
                consentId=doc["consentId"],
                parentId=doc["parentId"],
                consentVersion=doc.get("consentVersion"),
                policyVersion=doc.get("policyVersion"),
                verificationLevel=doc.get("verificationLevel"),
                legalGuardianVerified=bool(doc.get("legalGuardianVerified", False)),
                reason="Active granted consent found.",
            )

    return ConsentValidityCheck(
        studentId=student_id,
        purpose=validated_purpose,
        valid=False,
        status=latest_status,
        reason=f"No active granted consent; latest status is '{latest_status}'.",
    )


# ─── 5. Controlled Consent Decision Transition ───────────────────────────────

async def record_consent_decision(
    actor_user: Dict[str, Any],
    consent_id: str,
    decision_input: Any,
) -> ConsentPublicView:
    """
    Records a controlled consent decision ('granted', 'denied', or 'withdrawn')
    by the designated parent/guardian only. Enforces state machine transitions,
    atomic conditional updates, server-controlled timestamps, and audit logging.
    """
    doc = await validate_consent_ownership(
        actor_user,
        consent_id,
        require_parent_owner=True,
    )
    actor = _require_authenticated_actor(actor_user)
    d = _get_db()

    if isinstance(decision_input, ConsentDecisionInput):
        inp = decision_input
    else:
        try:
            inp = ConsentDecisionInput(**decision_input)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid consent decision payload: {exc.errors()[0].get('msg', 'validation failed')}",
            )

    if doc["studentId"] == actor["id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-consent is not permitted.",
        )

    now = int(time.time())
    doc = await _expire_record_if_needed(d, doc, now)
    current_status = doc["status"]
    target_status = inp.decision

    allowed = ALLOWED_CONSENT_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid consent state transition from '{current_status}' to '{target_status}'.",
        )

    update_fields: Dict[str, Any] = {"status": target_status, "updatedAt": now}
    if inp.reason:
        update_fields["decisionReason"] = inp.reason.strip()[:280]

    if target_status == "granted":
        if not inp.declarationAccepted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit guardian declaration acceptance is required to grant consent.",
            )
        # Note: A basic parent_links relationship authorizes dashboard access ONLY.
        # Until Phase 2C/2D legal verification workflows run, legalGuardianVerified
        # remains False even when a consent decision is recorded.
        if not await _has_active_parent_link(d, actor["id"], doc["studentId"]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="An active parent-student link is required before recording granted consent.",
            )
        update_fields["declarationAccepted"] = True
        update_fields["consentedAt"] = now
        # Once granted, clear pending TTL expiry (time-bound renewal policy belongs to Phase 2C/2E)
        update_fields["expiresAt"] = None
        if inp.declarationTextHash:
            update_fields["declarationTextHash"] = inp.declarationTextHash
        if inp.evidenceRef is not None:
            update_fields["evidenceRef"] = (
                inp.evidenceRef.model_dump()
                if hasattr(inp.evidenceRef, "model_dump")
                else inp.evidenceRef.dict()
            )
        audit_action = "CONSENT_GRANTED"
    elif target_status == "denied":
        update_fields["deniedAt"] = now
        audit_action = "CONSENT_DENIED"
    else:  # withdrawn
        update_fields["withdrawnAt"] = now
        update_fields["withdrawnByUserId"] = actor["id"]
        audit_action = "CONSENT_WITHDRAWN"

    res = await d.parental_consents.update_one(
        {"consentId": doc["consentId"], "status": current_status},
        {"$set": update_fields},
    )
    if not res or getattr(res, "modified_count", 0) != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Consent record state changed concurrently. Please refresh and try again.",
        )

    updated_doc = dict(doc)
    updated_doc.update(update_fields)

    await record_consent_audit_event(
        db_conn=d,
        consent_id=doc["consentId"],
        student_id=doc["studentId"],
        parent_id=doc["parentId"],
        purpose=doc["purpose"],
        event_type=audit_action,
        actor_user_id=actor["id"],
        actor_role=actor.get("role", "parent"),
        previous_status=current_status,
        new_status=target_status,
        consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
        policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
        verification_level=updated_doc.get("verificationLevel", "unverified"),
        verification_method=updated_doc.get("verificationMethod", "none"),
        note=inp.reason.strip()[:200] if inp.reason else None,
        timestamp=now,
    )

    return _to_public_view(updated_doc)


# ─── 6. Controlled Verification Metadata Update (Future Phase 2C/2D Hook) ────

async def mark_consent_record_verified(
    actor_user: Dict[str, Any],
    consent_id: str,
    *,
    verification_level: VerificationLevel,
    verification_method: VerificationMethod,
    evidence_ref: Optional[ConsentEvidenceRef] = None,
) -> ConsentPublicView:
    """
    Controlled internal verification hook for future Phase 2C/2D verification workflows.
    Prevents self-verification: students and parents CANNOT self-assign verified status.
    - 'system' (trusted server-side OTP/DigiLocker verification callbacks) may record
      'email_verified', 'id_verified', or 'school_attested'.
    - 'teacher' may record ONLY 'school_attested' for learners in their classroom.
    Does NOT grant consent.
    """
    actor = _require_authenticated_actor(actor_user)
    actor_role = actor.get("role", "student")
    if actor_role not in ("system", "teacher"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students and parents cannot self-verify consent records.",
        )
    if verification_level == "unverified" or verification_method == "none":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid verification level and method are required.",
        )
    if actor_role == "teacher" and verification_level != "school_attested":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teachers may only record 'school_attested' verification.",
        )

    d = _get_db()
    if actor_role == "system":
        doc = await d.parental_consents.find_one({"consentId": consent_id.strip()}, {"_id": 0})
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Consent record not found.",
            )
    else:
        doc = await validate_consent_ownership(actor, consent_id, require_parent_owner=False)

    now = int(time.time())

    # Only verified legal/government identity assertions set legalGuardianVerified=True.
    # Email OTP ('email_verified') and school attestation ('school_attested') remain distinct.
    is_legal_guardian = verification_level == "id_verified"
    ev_dict = None
    if evidence_ref is not None:
        ev_dict = evidence_ref.model_dump() if hasattr(evidence_ref, "model_dump") else evidence_ref.dict()
        if ev_dict.get("verifiedAt") is None:
            ev_dict["verifiedAt"] = now

    update_fields: Dict[str, Any] = {
        "verificationStatus": "verified",
        "verificationLevel": verification_level,
        "verificationMethod": verification_method,
        "legalGuardianVerified": is_legal_guardian,
        "updatedAt": now,
    }
    if ev_dict is not None:
        update_fields["evidenceRef"] = ev_dict

    await d.parental_consents.update_one(
        {"consentId": doc["consentId"], "status": doc["status"]},
        {"$set": update_fields},
    )

    updated_doc = dict(doc)
    updated_doc.update(update_fields)

    await record_consent_audit_event(
        db_conn=d,
        consent_id=doc["consentId"],
        student_id=doc["studentId"],
        parent_id=doc["parentId"],
        purpose=doc["purpose"],
        event_type="CONSENT_RECORD_VERIFIED",
        actor_user_id=actor["id"],
        actor_role=actor_role,
        previous_status=doc["status"],
        new_status=doc["status"],
        consent_version=doc.get("consentVersion", CURRENT_CONSENT_VERSION),
        policy_version=doc.get("policyVersion", CURRENT_POLICY_VERSION),
        verification_level=verification_level,
        verification_method=verification_method,
        note=f"Verification recorded via {verification_method}.",
        timestamp=now,
    )

    return _to_public_view(updated_doc)
