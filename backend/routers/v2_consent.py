"""
backend/routers/v2_consent.py — Phase 2C Guardian Verification & Consent Collection API.

Endpoints (mounted at /api/v2/consent):
- GET  /purposes                                   (Controlled purpose registry metadata)
- POST /requests                                   (Create pending consent request + honest delivery)
- GET  /parent/pending                             (Guardian's pending consent requests)
- GET  /parent/history                             (Guardian's consent history)
- GET  /students/{student_id}                      (Student / linked parent / classroom teacher view)
- GET  /{consent_id}                               (Safe public consent detail)
- POST /{consent_id}/verification/start            (Initiate bound Email OTP challenge)
- POST /{consent_id}/verification/confirm          (Verify & atomically consume OTP)
- POST /{consent_id}/verification/school-attest    (Teacher school-level attestation only)
- GET  /{consent_id}/verification/status           (Safe verification status summary)
- POST /{consent_id}/decision                      (Controlled grant / deny / withdraw decision)
- GET  /{consent_id}/audit                         (Read-only append-only audit trail)

Note: V2_PARENTAL_CONSENT_MODE remains 'off' in Phase 2C; existing V1/V2 learning
and AI endpoints are NOT blocked by this router.
"""
import logging
import time
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

import database.database as db_module
from deps.deps import get_current_user, require_parent, require_teacher
from models.v2_consent import (
    CURRENT_CONSENT_VERSION,
    CURRENT_POLICY_VERSION,
    ConsentAuditEvent,
    ConsentDecisionInput,
    ConsentDetailResponse,
    ConsentPublicView,
    ConsentPurposeDefinition,
    ConsentRequestCreate,
    ConsentRequestCreateResponse,
    SchoolAttestationInput,
    VerificationChallengeConfirmInput,
    VerificationChallengeCreateResponse,
    VerificationStatusResponse,
    list_consent_purposes,
)
from services.auth_rate_limiter import enforce_rate_limit
from services.consent import (
    confirm_email_otp_challenge,
    create_pending_consent_request,
    get_consent_audit_trail,
    get_parent_consent_history,
    get_student_consent_records,
    get_verification_status,
    notify_parent_consent_request,
    record_consent_audit_event,
    record_consent_decision,
    record_school_attestation,
    start_email_otp_challenge,
    validate_consent_ownership,
)
from services.consent.consent_service import _to_public_view

logger = logging.getLogger("dyslexaid.routers.v2_consent")
router = APIRouter(prefix="/v2/consent", tags=["V2 Parental Consent & Verification"])


@router.get("/purposes", response_model=List[ConsentPurposeDefinition])
async def list_purposes(current_user: dict = Depends(get_current_user)):
    """Lists controlled consent purpose definitions (no student PII)."""
    return list_consent_purposes()


@router.post("/requests", response_model=ConsentRequestCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_consent_request(
    request: Request,
    payload: ConsentRequestCreate,
    current_user: dict = Depends(get_current_user),
):
    """Creates a pending consent request and reports honest parent notification delivery status."""
    enforce_rate_limit(
        request,
        endpoint="consent_create",
        identifier=current_user["id"],
        max_attempts=10,
        window_seconds=900,
    )
    consent = await create_pending_consent_request(
        current_user,
        payload,
        source="api_v2_consent",
    )
    delivery = await notify_parent_consent_request(consent)
    return ConsentRequestCreateResponse(
        consent=consent,
        deliveryStatus=delivery["status"],
        deliveryMessage=delivery["message"],
    )


@router.get("/parent/pending", response_model=List[ConsentPublicView])
async def list_parent_pending_requests(
    parent: dict = Depends(require_parent),
):
    """Lists pending consent requests strictly belonging to the authenticated parent."""
    history = await get_parent_consent_history(parent, limit=200)
    return [item for item in history if item.status == "pending"]


@router.get("/parent/history", response_model=List[ConsentPublicView])
async def list_parent_consent_history(
    student_id: Optional[str] = Query(None),
    purpose: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    parent: dict = Depends(require_parent),
):
    """Lists consent history strictly scoped to the authenticated parent."""
    return await get_parent_consent_history(
        parent,
        student_id=student_id,
        purpose=purpose,
        limit=limit,
    )


@router.get("/students/{student_id}", response_model=List[ConsentPublicView])
async def list_student_consents(
    student_id: str,
    purpose: Optional[str] = Query(None),
    include_history: bool = Query(True),
    limit: int = Query(100, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    """Lists consent records for a student after enforcing student/parent/classroom authorization."""
    return await get_student_consent_records(
        current_user,
        student_id,
        purpose=purpose,
        include_history=include_history,
        limit=limit,
    )


@router.get("/{consent_id}", response_model=ConsentDetailResponse)
async def get_consent_detail(
    consent_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Returns safe public consent detail and verification summary for authorized callers."""
    doc = await validate_consent_ownership(current_user, consent_id, require_parent_owner=False)
    view = _to_public_view(doc)
    return ConsentDetailResponse(
        consent=view,
        verificationStatus=view.verificationStatus,
        verificationLevel=view.verificationLevel,
        verificationMethod=view.verificationMethod,
        legalGuardianVerified=view.legalGuardianVerified,
    )


@router.post("/{consent_id}/verification/start", response_model=VerificationChallengeCreateResponse)
async def start_verification(
    consent_id: str,
    request: Request,
    parent: dict = Depends(require_parent),
):
    """Starts a CSPRNG Email OTP challenge bound to (consentId, parentId, studentId, purpose)."""
    enforce_rate_limit(
        request,
        endpoint="consent_verify_start",
        identifier=parent["id"],
        max_attempts=5,
        window_seconds=900,
    )
    return await start_email_otp_challenge(parent, consent_id)


@router.post("/{consent_id}/verification/confirm", response_model=VerificationStatusResponse)
async def confirm_verification(
    consent_id: str,
    request: Request,
    payload: VerificationChallengeConfirmInput,
    parent: dict = Depends(require_parent),
):
    """Verifies and atomically consumes a single-use guardian Email OTP challenge."""
    enforce_rate_limit(
        request,
        endpoint="consent_verify_confirm",
        identifier=parent["id"],
        max_attempts=10,
        window_seconds=900,
    )
    return await confirm_email_otp_challenge(
        parent,
        consent_id,
        payload.challengeId,
        payload.otp,
    )


@router.post("/{consent_id}/verification/school-attest", response_model=VerificationStatusResponse)
async def school_attest_consent(
    consent_id: str,
    payload: SchoolAttestationInput,
    teacher: dict = Depends(require_teacher),
):
    """Records teacher school-level attestation (distinct from legal guardian verification)."""
    return await record_school_attestation(
        teacher,
        consent_id,
        payload.attestationRef,
        note=payload.note,
    )


@router.get("/{consent_id}/verification/status", response_model=VerificationStatusResponse)
async def verification_status(
    consent_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Returns safe verification status and active challenge metadata (no OTP or hashes)."""
    return await get_verification_status(current_user, consent_id)


@router.post("/{consent_id}/decision", response_model=ConsentPublicView)
async def submit_consent_decision(
    consent_id: str,
    request: Request,
    payload: ConsentDecisionInput,
    current_user: dict = Depends(get_current_user),
):
    """Records a controlled consent decision (granted / denied / withdrawn) by the owning parent."""
    enforce_rate_limit(
        request,
        endpoint="consent_decision",
        identifier=current_user["id"],
        max_attempts=20,
        window_seconds=900,
    )
    try:
        return await record_consent_decision(current_user, consent_id, payload)
    except HTTPException as exc:
        if exc.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN, status.HTTP_409_CONFLICT):
            # Best-effort audit of rejected decision attempts only when the consent record exists
            try:
                existing = await db_module.db.parental_consents.find_one(
                    {"consentId": consent_id.strip()},
                    {"_id": 0},
                )
                if existing:
                    await record_consent_audit_event(
                        db_conn=db_module.db,
                        consent_id=existing["consentId"],
                        student_id=existing["studentId"],
                        parent_id=existing["parentId"],
                        purpose=existing["purpose"],
                        event_type="CONSENT_DECISION_REJECTED",
                        actor_user_id=current_user.get("id", "unknown"),
                        actor_role=current_user.get("role", "student"),
                        previous_status=existing.get("status"),
                        new_status=existing.get("status"),
                        consent_version=existing.get("consentVersion", CURRENT_CONSENT_VERSION),
                        policy_version=existing.get("policyVersion", CURRENT_POLICY_VERSION),
                        verification_level=existing.get("verificationLevel", "unverified"),
                        verification_method=existing.get("verificationMethod", "none"),
                        note=f"Rejected ({exc.status_code}) target={payload.decision}",
                        timestamp=int(time.time()),
                    )
            except Exception:
                pass
        raise


@router.get("/{consent_id}/audit", response_model=List[ConsentAuditEvent])
async def get_consent_audit(
    consent_id: str,
    limit: int = Query(100, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    """Read-only retrieval of append-only audit events for an authorized consent record."""
    doc = await validate_consent_ownership(current_user, consent_id, require_parent_owner=False)
    return await get_consent_audit_trail(
        db_conn=db_module.db,
        consent_id=doc["consentId"],
        limit=limit,
    )
