"""backend/services/consent module — Phase 2B DPDP parental consent foundation."""
from .consent_audit import (
    record_consent_audit_event,
    get_consent_audit_trail,
)
from .consent_service import (
    create_pending_consent_request,
    get_student_consent_records,
    get_parent_consent_history,
    validate_consent_ownership,
    is_consent_active_and_valid,
    record_consent_decision,
    mark_consent_record_verified,
)
from .verification_service import (
    notify_parent_consent_request,
    start_email_otp_challenge,
    confirm_email_otp_challenge,
    record_school_attestation,
    get_verification_status,
)

__all__ = [
    "record_consent_audit_event",
    "get_consent_audit_trail",
    "create_pending_consent_request",
    "get_student_consent_records",
    "get_parent_consent_history",
    "validate_consent_ownership",
    "is_consent_active_and_valid",
    "record_consent_decision",
    "mark_consent_record_verified",
    "notify_parent_consent_request",
    "start_email_otp_challenge",
    "confirm_email_otp_challenge",
    "record_school_attestation",
    "get_verification_status",
]
