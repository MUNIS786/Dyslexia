"""
backend/models/v2_consent.py — Phase 2B DPDP Parental Consent Domain Model & Purpose Registry.

Establishes the foundational data structures for verifiable parental consent in
DyslexAid V2, aligned with docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md.

Important boundaries:
- A `parent_links` dashboard relationship is NOT a consent record and does NOT
  imply legal guardianship verification.
- Existence of these schemas does NOT establish legal compliance with the India
  DPDP Act, 2023. Enforcement, API routes, verification flows, and UI belong to
  Phases 2C–2E.
"""
from typing import Optional, List, Dict, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


# ─── Controlled Constants & Literals ─────────────────────────────────────────

CURRENT_CONSENT_VERSION = "2026.1"
CURRENT_POLICY_VERSION = "2026.1"
DEFAULT_PENDING_EXPIRY_SECONDS = 7 * 24 * 3600  # 7 days

ConsentStatus = Literal["pending", "granted", "denied", "withdrawn", "expired"]
ConsentDecision = Literal["granted", "denied", "withdrawn"]

ConsentRelationship = Literal["mother", "father", "legal_guardian", "parent"]

VerificationStatus = Literal["unverified", "verified", "failed"]
VerificationLevel = Literal["unverified", "email_verified", "id_verified", "school_attested"]
VerificationMethod = Literal[
    "none",
    "email_otp",
    "signed_declaration_plus_email",
    "digilocker_id_token",
    "school_verified_guardian",
    "admin_override",
]

ConsentCollectionMethod = Literal[
    "parent_portal",
    "student_request",
    "teacher_initiated",
    "api_service",
    "system_migration",
]

ConsentPurpose = Literal[
    "coreLearningAccount",
    "dyslexiaScreeningAndProfiling",
    "adaptiveLearningAndProgress",
    "speechAndReadingAnalysis",
    "thirdPartyAiTutorAndGemini",
    "teacherClassroomSharing",
]

ConsentAuditAction = Literal[
    "CONSENT_REQUEST_CREATED",
    "CONSENT_REQUEST_DELIVERY_REPORTED",
    "CONSENT_GRANTED",
    "CONSENT_DENIED",
    "CONSENT_WITHDRAWN",
    "CONSENT_EXPIRED",
    "CONSENT_RECORD_VERIFIED",
    "CONSENT_DECISION_REJECTED",
    "VERIFICATION_CHALLENGE_CREATED",
    "VERIFICATION_CHALLENGE_DELIVERY_FAILED",
    "VERIFICATION_SUCCEEDED",
    "VERIFICATION_FAILED",
    "VERIFICATION_EXPIRED",
    "VERIFICATION_LOCKED",
]

OTP_TTL_SECONDS = 600  # 10 minutes
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
DeliveryStatus = Literal[
    "sent_smtp",
    "recorded_console",
    "failed_not_configured",
    "failed_smtp",
    "not_attempted",
]

ACTIVE_CONSENT_STATUSES = ("pending", "granted")
TERMINAL_CONSENT_STATUSES = ("denied", "withdrawn", "expired")

# Strict, server-enforced consent state machine.
# Terminal states are immutable: re-consent creates a new versioned record.
ALLOWED_CONSENT_TRANSITIONS: Dict[str, frozenset[str]] = {
    "pending": frozenset({"granted", "denied", "withdrawn", "expired"}),
    "granted": frozenset({"withdrawn", "expired"}),
    "denied": frozenset(),
    "withdrawn": frozenset(),
    "expired": frozenset(),
}


# ─── Controlled Purpose Registry ─────────────────────────────────────────────

class ConsentPurposeDefinition(BaseModel):
    """Metadata describing a controlled data-processing purpose."""
    model_config = ConfigDict(frozen=True)

    purposeId: ConsentPurpose
    label: str
    description: str
    dataCategories: List[str]
    consentRequired: bool = True
    requiresExternalTransfer: bool = False
    canBeRequestedBy: List[Literal["student", "parent", "teacher"]]
    canBeGrantedOrWithdrawnBy: List[Literal["parent"]]
    behaviorWhenMissing: str
    behaviorWhenWithdrawn: str


CONSENT_PURPOSE_REGISTRY: Dict[str, ConsentPurposeDefinition] = {
    "coreLearningAccount": ConsentPurposeDefinition(
        purposeId="coreLearningAccount",
        label="Core Learning Account & Documents",
        description="Maintaining the learner account, personal library, and document OCR uploads.",
        dataCategories=["users (profile metadata)", "libraries", "uploaded OCR scans (transient)"],
        consentRequired=True,
        requiresExternalTransfer=False,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Restrict personal document scan and learner account processing until granted.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Immediately pause account processing and offer erasure/export workflow.",
    ),
    "dyslexiaScreeningAndProfiling": ConsentPurposeDefinition(
        purposeId="dyslexiaScreeningAndProfiling",
        label="Dyslexia Screening & Reading Profile",
        description="Processing screening questionnaire responses, cognitive domain scores, and non-clinical indicator projections.",
        dataCategories=["screening_results", "prediction_history", "users.readingProfile"],
        consentRequired=True,
        requiresExternalTransfer=False,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Block screening submission and profile computation with 403.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Stop new screenings/profiling and restrict further profile-based adaptation.",
    ),
    "adaptiveLearningAndProgress": ConsentPurposeDefinition(
        purposeId="adaptiveLearningAndProgress",
        label="Adaptive Learning, Progress & Rewards",
        description="Tracking activity attempts, ZPD difficulty tier, reading progress trends, recommendations, and non-competitive gamification.",
        dataCategories=[
            "learner_profiles",
            "learning_states",
            "activity_attempts",
            "adaptive_recommendations",
            "progress",
            "daily_tasks",
            "gamification_summaries",
            "reward_events",
        ],
        consentRequired=True,
        requiresExternalTransfer=False,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Block adaptive attempt persistence, profile recalibration, and insights generation.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Freeze adaptive updates and progress analytics immediately.",
    ),
    "speechAndReadingAnalysis": ConsentPurposeDefinition(
        purposeId="speechAndReadingAnalysis",
        label="Reading Coach & Speech Alignment Analysis",
        description="Recording reading sessions, comprehension answers, and derived STT alignment metrics (raw audio is never stored).",
        dataCategories=["reading_sessions", "speech_reading_analyses (derived metrics only)"],
        consentRequired=True,
        requiresExternalTransfer=False,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Block reading session persistence and speech transcript alignment.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Stop new reading/speech analyses immediately.",
    ),
    "thirdPartyAiTutorAndGemini": ConsentPurposeDefinition(
        purposeId="thirdPartyAiTutorAndGemini",
        label="External AI Tutor & Text Simplification",
        description="Transmitting minimized educational prompts and context to external LLM providers (Google Gemini, Anthropic Claude, or configured gateway).",
        dataCategories=["tutor_conversations", "minimized educational prompts", "learning tier/language signals"],
        consentRequired=True,
        requiresExternalTransfer=True,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Block external LLM API egress; allow deterministic offline fallback only if core consent permits.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Immediately block all external LLM requests for this learner.",
    ),
    "teacherClassroomSharing": ConsentPurposeDefinition(
        purposeId="teacherClassroomSharing",
        label="Teacher Classroom Sharing",
        description="Sharing learner progress summaries, assignments, interventions, and analytics with the enrolled classroom teacher.",
        dataCategories=["classroom roster visibility", "submissions", "teacher analytics rollups", "interventions"],
        consentRequired=True,
        requiresExternalTransfer=False,
        canBeRequestedBy=["student", "parent", "teacher"],
        canBeGrantedOrWithdrawnBy=["parent"],
        behaviorWhenMissing="Planned (Phase 2C): Exclude learner from teacher drill-downs and analytics summaries.",
        behaviorWhenWithdrawn="Planned (Phase 2C): Immediately remove learner detail access from teacher analytics views.",
    ),
}


def get_purpose_definition(purpose: str) -> Optional[ConsentPurposeDefinition]:
    """Returns the registry entry for a controlled purpose identifier, or None."""
    if not isinstance(purpose, str):
        return None
    return CONSENT_PURPOSE_REGISTRY.get(purpose.strip())


def list_consent_purposes() -> List[ConsentPurposeDefinition]:
    """Returns all registered consent purposes."""
    return list(CONSENT_PURPOSE_REGISTRY.values())


# ─── Evidence & Domain Record Models ─────────────────────────────────────────

class ConsentEvidenceRef(BaseModel):
    """
    Opaque, minimized verification evidence metadata.
    Never stores raw government IDs, raw OTP codes, or sensitive documents.
    """
    model_config = ConfigDict(extra="forbid")

    provider: Optional[str] = Field(None, max_length=64)
    tokenHash: Optional[str] = Field(None, max_length=128)
    attestationRef: Optional[str] = Field(None, max_length=128)
    verifiedAt: Optional[int] = None


class ConsentRecord(BaseModel):
    """
    Canonical `db.parental_consents` document schema.
    One document tracks the lifecycle of a single (studentId, parentId, purpose) version.
    """
    model_config = ConfigDict(extra="forbid")

    consentId: str
    studentId: str
    parentId: str
    relationship: ConsentRelationship = "parent"
    purpose: ConsentPurpose
    status: ConsentStatus = "pending"

    consentVersion: str = CURRENT_CONSENT_VERSION
    policyVersion: str = CURRENT_POLICY_VERSION
    recordVersion: int = Field(1, ge=1)
    previousConsentId: Optional[str] = None

    verificationStatus: VerificationStatus = "unverified"
    verificationLevel: VerificationLevel = "unverified"
    verificationMethod: VerificationMethod = "none"
    legalGuardianVerified: bool = False
    evidenceRef: Optional[ConsentEvidenceRef] = None

    collectionMethod: ConsentCollectionMethod = "api_service"
    source: str = Field("backend_service", max_length=64)
    declarationAccepted: bool = False
    declarationTextHash: Optional[str] = Field(None, max_length=128)
    noticeLanguage: str = Field("en", max_length=12)

    requestedByUserId: str
    requestedByRole: Literal["student", "parent", "teacher", "system"]
    requestedAt: int
    consentedAt: Optional[int] = None
    deniedAt: Optional[int] = None
    withdrawnAt: Optional[int] = None
    withdrawnByUserId: Optional[str] = None
    decisionReason: Optional[str] = Field(None, max_length=280)
    expiresAt: Optional[int] = None
    createdAt: int
    updatedAt: int


class ConsentPublicEvidence(BaseModel):
    """Sanitized evidence view safe for authorized callers (strips tokenHash)."""
    provider: Optional[str] = None
    hasAttestationRef: bool = False
    verifiedAt: Optional[int] = None


class ConsentPublicView(BaseModel):
    """Safe representation returned by service read operations (no token hashes or raw metadata)."""
    consentId: str
    studentId: str
    parentId: str
    relationship: ConsentRelationship
    purpose: ConsentPurpose
    status: ConsentStatus
    consentVersion: str
    policyVersion: str
    recordVersion: int
    previousConsentId: Optional[str] = None
    verificationStatus: VerificationStatus
    verificationLevel: VerificationLevel
    verificationMethod: VerificationMethod
    legalGuardianVerified: bool
    evidence: Optional[ConsentPublicEvidence] = None
    collectionMethod: ConsentCollectionMethod
    declarationAccepted: bool
    noticeLanguage: str
    requestedAt: int
    consentedAt: Optional[int] = None
    deniedAt: Optional[int] = None
    withdrawnAt: Optional[int] = None
    expiresAt: Optional[int] = None
    createdAt: int
    updatedAt: int


class ConsentValidityCheck(BaseModel):
    """Result of checking whether valid consent exists for a (studentId, purpose) pair."""
    studentId: str
    purpose: ConsentPurpose
    valid: bool
    status: Optional[ConsentStatus] = None
    consentId: Optional[str] = None
    parentId: Optional[str] = None
    consentVersion: Optional[str] = None
    policyVersion: Optional[str] = None
    verificationLevel: Optional[VerificationLevel] = None
    legalGuardianVerified: bool = False
    reason: str


# ─── Controlled Input DTOs (Mass-Assignment Protected) ───────────────────────

class ConsentRequestCreate(BaseModel):
    """Validated input for creating a pending consent request. Forbids extra fields."""
    model_config = ConfigDict(extra="forbid")

    studentId: str = Field(..., min_length=1, max_length=128)
    parentId: str = Field(..., min_length=1, max_length=128)
    purpose: ConsentPurpose
    relationship: ConsentRelationship = "parent"
    collectionMethod: ConsentCollectionMethod = "api_service"
    noticeLanguage: str = Field("en", min_length=2, max_length=12)
    consentVersion: str = Field(CURRENT_CONSENT_VERSION, min_length=1, max_length=32)
    policyVersion: str = Field(CURRENT_POLICY_VERSION, min_length=1, max_length=32)
    expiresInSeconds: Optional[int] = Field(
        DEFAULT_PENDING_EXPIRY_SECONDS,
        ge=60,
        le=365 * 24 * 3600,
    )

    @field_validator("studentId", "parentId")
    @classmethod
    def strip_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Identifier cannot be empty or whitespace.")
        return cleaned


class ConsentDecisionInput(BaseModel):
    """
    Validated input for recording a controlled consent decision.
    Explicitly forbids arbitrary status overrides or protected field assignment.
    """
    model_config = ConfigDict(extra="forbid")

    decision: ConsentDecision
    declarationAccepted: bool = False
    declarationTextHash: Optional[str] = Field(None, max_length=128)
    reason: Optional[str] = Field(None, max_length=280)
    evidenceRef: Optional[ConsentEvidenceRef] = None


# ─── Immutable Audit Event Schema ────────────────────────────────────────────

class ConsentAuditEvent(BaseModel):
    """
    Append-only `db.consent_audit_logs` document schema.
    Stores no raw names, emails, transcripts, OTPs, tokens, or government IDs.
    """
    model_config = ConfigDict(extra="forbid")

    eventId: str
    consentId: str
    studentId: str
    parentId: str
    purpose: ConsentPurpose
    eventType: ConsentAuditAction
    actorUserId: str
    actorRole: Literal["student", "parent", "teacher", "system"]
    previousStatus: Optional[ConsentStatus] = None
    newStatus: ConsentStatus
    consentVersion: str
    policyVersion: str
    verificationLevel: VerificationLevel = "unverified"
    verificationMethod: VerificationMethod = "none"
    note: Optional[str] = Field(None, max_length=200)
    timestamp: int


# ─── Phase 2C: Guardian Verification & Collection API DTOs ───────────────────

class VerificationChallengeCreateResponse(BaseModel):
    """Safe response after initiating a guardian verification challenge (never contains OTP or hash)."""
    challengeId: str
    consentId: str
    verificationMethod: VerificationMethod = "email_otp"
    expiresAt: int
    cooldownSeconds: int = OTP_RESEND_COOLDOWN_SECONDS
    maxAttempts: int = OTP_MAX_ATTEMPTS
    deliveryStatus: DeliveryStatus
    deliveryMessage: str
    legalGuardianVerified: bool = False


class VerificationChallengeConfirmInput(BaseModel):
    """Validated input for confirming an email OTP challenge. Forbids extra fields."""
    model_config = ConfigDict(extra="forbid")

    challengeId: str = Field(..., min_length=1, max_length=128)
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("challengeId")
    @classmethod
    def strip_challenge_id(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("challengeId cannot be empty.")
        return cleaned


class SchoolAttestationInput(BaseModel):
    """Validated input for teacher school-level attestation (distinct from legal guardianship)."""
    model_config = ConfigDict(extra="forbid")

    attestationRef: str = Field(..., min_length=3, max_length=128)
    note: Optional[str] = Field(None, max_length=200)

    @field_validator("attestationRef")
    @classmethod
    def strip_attestation_ref(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("attestationRef must be at least 3 characters.")
        return cleaned


class VerificationStatusResponse(BaseModel):
    """Safe verification summary for a consent record (never contains OTPs or token hashes)."""
    consentId: str
    studentId: str
    parentId: str
    purpose: ConsentPurpose
    consentStatus: ConsentStatus
    verificationStatus: VerificationStatus
    verificationLevel: VerificationLevel
    verificationMethod: VerificationMethod
    legalGuardianVerified: bool = False
    activeChallengeId: Optional[str] = None
    activeChallengeExpiresAt: Optional[int] = None
    activeChallengeAttemptsRemaining: Optional[int] = None
    note: str = (
        "Email OTP and school attestation are technical/administrative checks and do NOT "
        "by themselves establish legally verified guardianship under the DPDP Act."
    )


class ConsentRequestCreateResponse(BaseModel):
    """Response for consent request creation including honest delivery status."""
    consent: ConsentPublicView
    deliveryStatus: DeliveryStatus = "not_attempted"
    deliveryMessage: str = "Consent request recorded."


class ConsentDetailResponse(BaseModel):
    """Safe consent detail response with verification summary."""
    consent: ConsentPublicView
    verificationStatus: VerificationStatus
    verificationLevel: VerificationLevel
    verificationMethod: VerificationMethod
    legalGuardianVerified: bool = False
