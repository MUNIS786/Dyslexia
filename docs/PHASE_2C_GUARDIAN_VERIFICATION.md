# DyslexAid V2 — Phase 2C: Guardian Verification & Consent Collection

**Date:** December 24, 2026  
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`  
**Branch:** `main` (base commit `2babd38`)  
**Status:** Implemented & Tested (**Application-Wide Consent Enforcement Still `off` — `V2_PARENTAL_CONSENT_MODE="off"`**)

> **Legal & Compliance Notice:** Email OTP verification confirms mailbox access only (`verificationLevel="email_verified"`, `legalGuardianVerified=False`), and school attestation confirms administrative classroom verification only (`verificationLevel="school_attested"`, `legalGuardianVerified=False`). Neither mechanism — nor this technical implementation — establishes legally verified guardianship or full compliance with India's Digital Personal Data Protection Act, 2023 (DPDP Act). External government identity integrations (e.g., DigiLocker/Aadhaar) are **not** implemented.

---

## 1. Architecture & Design Decisions

Phase 2C builds directly on the Phase 2B foundation (`backend/models/v2_consent.py`, `backend/services/consent/`):

1. **Email OTP via existing provider abstraction (`EmailService`):** Chosen because no SMS, DigiLocker, or government ID provider exists in the repository. Unconfigured SMTP or `console` mode never pretends live delivery succeeded; every call returns an explicit `deliveryStatus` (`sent_smtp | recorded_console | failed_not_configured | failed_smtp | not_attempted`).
2. **Strict separation of verification vs. legal guardianship vs. consent grant:**
   - Completing Email OTP or school attestation **never** grants consent automatically.
   - Only future `id_verified` assertions can set `legalGuardianVerified=True` (updated `mark_consent_record_verified` so `school_attested` keeps `legalGuardianVerified=False`).
   - Basic `parent_links` remain dashboard relationships only.
3. **Transient challenge storage with MongoDB TTL:** `db.consent_verification_challenges` stores short-lived (10-minute) HMAC-SHA256-hashed OTP challenges with `expiresAt` as a UTC `datetime` and a TTL index (`expireAfterSeconds=0`), while `parental_consents` and `consent_audit_logs` remain **non-TTL**.
4. **Backward compatibility:** `V2_PARENTAL_CONSENT_MODE` stays `"off"`. No existing V1/V2 authentication, learning, AI tutor, teacher, parent, or accessibility endpoints are altered or blocked.

---

## 2. Consent Collection & Verification API Endpoints (`/api/v2/consent`)

Mounted in `backend/main.py` via `backend/routers/v2_consent.py`:

| Method & Path | Caller Role / Guard | Rate Limit | Summary |
|---|---|---|---|
| `GET /api/v2/consent/purposes` | Authenticated (`get_current_user`) | — | Controlled 6-purpose registry metadata (no student PII) |
| `POST /api/v2/consent/requests` | `student`, `parent`, `teacher` | 10 / 15m | Creates versioned `pending` consent request, triggers honest parent email notice, audits `CONSENT_REQUEST_DELIVERY_REPORTED` |
| `GET /api/v2/consent/parent/pending` | `require_parent` | — | Lists pending requests strictly for `parentId == parent["id"]` |
| `GET /api/v2/consent/parent/history` | `require_parent` | — | Consent history strictly for `parentId == parent["id"]` (`student_id`, `purpose` filters) |
| `GET /api/v2/consent/students/{student_id}` | `get_current_user` (self / linked parent / classroom teacher) | — | Lists consent records for a student |
| `GET /api/v2/consent/{consent_id}` | Authorized owner (`validate_consent_ownership`) | — | Returns `ConsentDetailResponse` (`ConsentPublicView` + verification summary) |
| `POST /api/v2/consent/{consent_id}/verification/start` | `require_parent` (owner only) | 5 / 15m (+ 60s cooldown) | Issues CSPRNG 6-digit Email OTP bound to `(consentId, parentId, studentId, purpose)` |
| `POST /api/v2/consent/{consent_id}/verification/confirm` | `require_parent` (owner only) | 10 / 15m | Constant-time OTP verification, atomic single-use consume, attempt lockout (5) |
| `POST /api/v2/consent/{consent_id}/verification/school-attest` | `require_teacher` (classroom only) | — | Records `school_attested` (`legalGuardianVerified=False`) with opaque `attestationRef` |
| `GET /api/v2/consent/{consent_id}/verification/status` | Authorized owner | — | Safe verification & active challenge metadata (no OTP/hash) |
| `POST /api/v2/consent/{consent_id}/decision` | Owning `parent` only | 20 / 15m | Controlled `granted / denied / withdrawn` decision; audits rejected attempts |
| `GET /api/v2/consent/{consent_id}/audit` | Authorized owner | — | Read-only append-only audit trail |

All request DTOs use `ConfigDict(extra="forbid")` to reject mass assignment with HTTP `422`. Responses strip raw OTPs, `otpHash`, and `evidenceRef.tokenHash`.

---

## 3. Guardian Verification Workflow

1. **Request created:** `POST /api/v2/consent/requests` creates a `pending` record (`verificationStatus="unverified"`, `verificationLevel="unverified"`, `legalGuardianVerified=False`) and dispatches a minimal email notification via `EmailService.send_consent_request_notification`.
2. **OTP challenge initiated:** Owning parent calls `POST /api/v2/consent/{id}/verification/start`. Prior active challenges for `(consentId, parentId)` are marked `superseded`. If email delivery fails (`failed_not_configured` / `failed_smtp`), the challenge is marked `delivery_failed` and `VERIFICATION_CHALLENGE_DELIVERY_FAILED` is audited.
3. **OTP confirmed:** Owning parent submits `challengeId` and 6-digit `otp` to `POST /api/v2/consent/{id}/verification/confirm`. On success:
   - Challenge atomically transitions to `status="verified"`, `used=True`.
   - Consent record updates to `verificationStatus="verified"`, `verificationLevel="email_verified"`, `verificationMethod="email_otp"`, `legalGuardianVerified=False`.
   - Consent `status` remains unchanged until the parent submits an explicit decision.
4. **School attestation (optional / distinct):** Enrolled classroom teacher calls `POST /api/v2/consent/{id}/verification/school-attest` with an opaque `attestationRef`. Sets `verificationLevel="school_attested"` and `legalGuardianVerified=False`.

---

## 4. OTP Security Controls (`backend/services/consent/verification_service.py`)

- **CSPRNG generation:** `f"{secrets.randbelow(1_000_000):06d}"` (never `random`).
- **Context-bound HMAC-SHA256 hashing:** Digest incorporates `challengeId:parentId:studentId:purpose:otp` keyed with `get_jwt_secret()`. Raw OTP is dropped immediately after dispatch and never persisted or logged.
- **Constant-time check:** `hmac.compare_digest`.
- **Expiry:** `600s` (10 min), stored as UTC `datetime` on `expiresAt` with MongoDB TTL index (`expireAfterSeconds=0`) **plus** explicit application-level expiry validation.
- **Attempt limit & lockout:** `5` wrong attempts atomically increment `attempts` and lock the challenge (`status="locked"`, HTTP `429`, `VERIFICATION_LOCKED`).
- **Resend cooldown:** `60s` per `(consentId, parentId)` (skipped when the previous challenge failed delivery).
- **Atomic single-use consumption:** Conditional `update_one` verifies `challengeId`, `consentId`, `parentId`, `studentId`, `purpose`, `status="active"`, `used=False`, `attempts < maxAttempts`, and unexpired `expiresAt`, requiring `modified_count == 1`.
- **Log redaction:** Extended `RedactingFilter` in `backend/core/logging_config.py` to mask `otp`, `otpCode`, and `otpHash`. `EmailService.send_guardian_otp_email` logs `otp=[REDACTED_OTP]`.
- **Deletion cleanup:** `account_deletion_service.py` deletes transient `consent_verification_challenges` for deleted student and parent accounts.

---

## 5. Authorization Rules

- Every endpoint validates active account status and `token_version` via `get_current_user`, `require_parent`, or `require_teacher`.
- Students cannot start/confirm verification, self-verify, or submit consent decisions (`403`).
- Parents cannot access, verify, or decide another family's consent records (`403`).
- Teachers cannot start OTP verification, claim legal guardianship, or grant parental consent (`403`), and school attestation is restricted to enrolled classroom learners (`403`).
- Self-consent (`studentId == parentId` or matching emails) is rejected (`403`).
- Challenges are strictly bound to `(consentId, parentId, studentId, purpose)` and fail with `403` on any mismatch.

---

## 6. Audit-Event Design

Added append-only event types to `ConsentAuditAction`:
- `CONSENT_REQUEST_DELIVERY_REPORTED`
- `VERIFICATION_CHALLENGE_CREATED`
- `VERIFICATION_CHALLENGE_DELIVERY_FAILED`
- `VERIFICATION_SUCCEEDED`
- `VERIFICATION_FAILED`
- `VERIFICATION_EXPIRED`
- `VERIFICATION_LOCKED`
- `CONSENT_DECISION_REJECTED`

No update/delete helpers exist for `consent_audit_logs`. Events contain no raw OTPs, `otpHash` values, passwords, tokens, names, or email addresses.

---

## 7. Configuration & Deployment Requirements

- **Environment variables:**
  - `V2_PARENTAL_CONSENT_MODE` (default `"off"` — keep `"off"` until Phases 2D–2E and legal review).
  - `EMAIL_PROVIDER` (`"console"` default for dev/test; set `"smtp"` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, and `EMAIL_FROM` for live OTP delivery).
  - `JWT_SECRET` (used to key HMAC-SHA256 OTP hashes; rotate carefully in production as rotating invalidates in-flight 10-minute challenges).
- **Database indexes:** `init_consent_indexes` creates `consent_verification_challenges` indexes (`uniq_challenge_id`, `idx_challenge_consent_status`, `idx_challenge_parent_created_desc`, TTL `expiresAt_1`) idempotently on startup.

---

## 8. Test Commands & Exact Results

- **New test suite:** `backend/test_phase2c_guardian_verification.py` (`8` test methods covering auth/account states, cross-family/role isolation, valid OTP flow + replay + cooldown + concurrent consumption + audit hygiene, wrong-attempt lockout + expiry + context mismatch, honest delivery failure handling, school attestation distinction, consent collection API + concurrent decisions + mass assignment, and OTP log redaction).
- **Isolated real MongoDB check (`dyslexaid_phase2c_verify`, dropped after test):** Verified idempotent index creation, `expiresAt_1` TTL (`expireAfterSeconds=0`), `uniq_challenge_id` duplicate rejection, and atomic single-use `update_one`.
- **Targeted regression suite:** `python -m pytest test_phase2c_guardian_verification.py test_phase2b_consent_foundation.py test_phase2a_security_idor.py test_parent_seed.py test_phase11_parent_portal.py -q --tb=short` → **63 passed, 0 failed, 0 skipped in 19.64s**.
- **Full backend test suite:** `python -m pytest backend/ -q --tb=short` (CI env: `ENV=test`, `CHAT_OFFLINE_MODE=true`, `DB_NAME=dyslexaid_test`) → **487 passed, 0 failed, 0 skipped in 39.01s**.

---

## 9. Known Limitations & Unresolved Risks

- **Not legal compliance / no DigiLocker or Aadhaar integration:** Email OTP confirms mailbox access only; legal sufficiency of VPC under DPDP Rules must be confirmed by qualified legal counsel.
- **No SMTP configured locally:** Default `EMAIL_PROVIDER=console` records dev emails in memory without live delivery.
- **In-memory rate limiter:** `AuthRateLimiter` is per-process memory (does not share state across multiple workers/replicas); production deployments should back rate limiting with Redis or an API gateway.
- **No frontend consent UX yet:** Screens and modals belong to Phase 2D.
- **No application-wide route blocking yet:** `V2_PARENTAL_CONSENT_MODE` stays `"off"`; centralized `require_consent(purpose)` enforcement and unified AI egress gating belong to Phase 2D/2E.
- **Audit log retention policy:** Pending legal counsel determination; account-deletion hooks for `parental_consents` / `consent_audit_logs` remain deferred.

---

## 10. Remaining Work for Phases 2D and 2E

- **Phase 2D:** Frontend Guardian Verification & Consent Center UI, Student Pending Consent Gate, localized privacy notices, Delete Account UI, and consent-aware graceful degradation.
- **Phase 2E:** Legal counsel review sign-off (DPDP Section 11), centralized `require_consent(purpose)` guard & unified AI egress gateway, demo consent seeding, and phased rollout (`audit` → `new_users` → `enforce_all`).
