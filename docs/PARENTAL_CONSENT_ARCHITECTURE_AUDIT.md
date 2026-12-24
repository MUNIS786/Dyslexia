# DyslexAid V2 — Milestone 2: Parental Consent & Child Data Protection Architecture Audit

**Document Status:** Technical Audit & Architecture Design (No Code Modified)  
**Date:** December 2026  
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`  
**Branch:** `main`  
**Scope:** Full-stack audit of authentication, parent–child linking, account deletion, AI/LLM egress, student data collections, teacher/parent access controls, frontend flows, and automated test coverage, paired with a production-ready parental consent architecture for DyslexAid V2.

---

## Table of Contents

1. [Existing Implementation Findings](#1-existing-implementation-findings)
2. [Current Security & Privacy Gaps](#2-current-security--privacy-gaps)
3. [Recommended Database Schema](#3-recommended-database-schema)
4. [API Endpoint Design](#4-api-endpoint-design)
5. [Consent Lifecycle Architecture & Diagrams](#5-consent-lifecycle-architecture--diagrams)
6. [Backend Enforcement & Data-Processing Protection](#6-backend-enforcement--data-processing-protection)
7. [Frontend Changes Required](#7-frontend-changes-required)
8. [Migration & Rollout Strategy](#8-migration--rollout-strategy)
9. [Test Strategy](#9-test-strategy)
10. [Phased Implementation Roadmap](#10-phased-implementation-roadmap)
11. [Legal-Review Questions (India DPDP Act & Rules)](#11-legal-review-questions-india-dpdp-act--rules)

---

## 1. Existing Implementation Findings

### 1.1 Registration, Authentication & Session Management
- **Backend Auth Router (`backend/routers/auth.py`):**
  - `POST /api/auth/signup` (`SignupReq`) accepts `name`, `email`, `password`, `confirmPassword`, `role`, `schoolName`, `age`, and `languages`.
  - Role assignment (`auth.py:128`) restricts `role` to `("student", "teacher", "parent")` and safely defaults unrecognized values (such as `"admin"`) to `"student"`.
  - `age` is `Optional[int] = None` with no server-side age gating, parental email requirement, or minor-status flag.
  - Password complexity (`_validate_password_strength`, `auth.py:25-31`) enforces `>= 8` characters, at least one letter, and one digit/special character; passwords are hashed with `bcrypt` (`deps/deps.py:21-23`).
  - Email verification (`auth.py:133, 178-190`) defaults to `REQUIRE_EMAIL_VERIFICATION = false` (`core/config.py:39`). Even when `REQUIRE_EMAIL_VERIFICATION = true`, `/api/auth/signup` still mints and returns a working JWT (`token = make_token(...)`, `auth.py:191-196`) while setting `requiresVerification: True`. `POST /api/auth/signin` checks `emailVerified` only when `REQUIRE_EMAIL_VERIFICATION` is `true` (`auth.py:213-217`).
  - Sliding-window rate limiting (`services/auth_rate_limiter.py`) is applied to `signup`, `signin`, `forgot_password`, `reset_password`, `verify_email`, `resend_verification`, and `delete_account`.
- **JWT & Auth Guards (`backend/deps/deps.py`):**
  - `make_token(user_id, token_version=1)` creates HS256 JWTs with `sub`, `token_version`, `iat`, and `exp` (30 days default, `JWT_EXP_DAYS = 30`).
  - `get_current_user` (`deps.py:72-83`) loads the user from `db.users`, rejects `disabled == True` or `deletionState in ("pending", "deleted")` with HTTP `403`, and rejects stale tokens where `db.token_version > token_version` with HTTP `401`.
  - Role guards `require_teacher` (`deps.py:86-91`) and `require_parent` (`deps.py:94-99`) enforce `role == "teacher"` and `role == "parent"` respectively. There is no `require_student` or `require_consent` dependency.
- **SSE Notifications Exception (`backend/routers/notifications.py`):**
  - `GET /api/notifications/stream` (`notifications.py:25-30`) takes `?token=JWT` as a query parameter and validates it using `verify_token(token)` instead of `get_current_user`. It does not check `disabled`, `deletionState`, or `token_version`.

### 1.2 Parent–Child Invitation, Linking & Portal Access
- **Database Collections (`backend/database/database.py:234-244`):**
  - `parent_invitations` (indexed on `(studentId, status)` and `codeHash`).
  - `parent_links` (indexed on `(parentId, studentId)` unique, `parentId`, `studentId`).
  - `parent_requests` (indexed on `(parentId, studentId)` and `studentId` — currently unused in favor of `parent_links` with `status: "pending"`).
- **Linking Workflows (`backend/routers/v2_parent.py`, `backend/services/parent/parent_service.py`):**
  - **Pathway A (Invitation Code):** `POST /api/v2/parent/invitations/generate` allows either the student themselves (`user_role == "student"`) or an enrolled student's classroom teacher (`user_role == "teacher"`) to generate a 48-hour, single-use `PLC-XXXX-XXXX` code stored as a SHA-256 hash (`_hash_code`). A parent redeems it via `POST /api/v2/parent/link/claim-code`, which immediately creates an `active` record in `db.parent_links` (`verifiedBy: "invitation_code"`).
  - **Pathway B (Direct Request):** `POST /api/v2/parent/link/request` accepts `studentIdentifier` (email or user ID) and creates a `pending` record in `db.parent_links`. Approval (`POST /api/v2/parent/student/requests/{request_id}/approve`) can be executed by **either the student (`user_id == student_id`) or the student's classroom teacher**.
  - **Revocation:** Either the linked parent (`POST /api/v2/parent/links/{link_id}/revoke`) or the student (`POST /api/v2/parent/student/links/{link_id}/revoke`) can revoke an active link immediately (`status: "revoked"`).
- **Parent Access Verification & Shielding:**
  - `verify_parent_student_access(parent_id, student_id)` (`parent_service.py:455-471`) checks `db.parent_links` for `status == "active"`. It is invoked across `v2_parent.py`, `learning_insights.py:738`, `learning_recommendations.py:614`, and `personalized_content.py:1002`.
  - Parent views exclude private AI tutor transcripts (`db.tutor_conversations`), raw audio (not stored), and teacher notes (`db.teacher_notes`).
  - **No Parental Consent Record Exists:** `parent_links` models *parental visibility/connection* to a learner dashboard, NOT legal/verifiable parental consent for collecting and processing the child's data. A student can use all features (including screening, AI tutor, speech analysis, and Gemini calls) with zero parent account or consent.

### 1.3 Account Deletion & JWT Invalidation
- **Implementation (`backend/routers/auth.py:411-429`, `backend/services/account_deletion_service.py`):**
  - `POST /api/auth/delete-account` is rate-limited (5/min), derives `user_id` strictly from `get_current_user`, requires current password re-authentication, and requires exact phrase `"DELETE_MY_ACCOUNT"`.
  - **3-Phase Saga:**
    1. **Tombstone:** Sets `disabled: True`, `deletionState: "pending"`, `deletionRequestedAt`, and increments `token_version` (`$inc: {"token_version": 1}`), invalidating active JWTs across `get_current_user`-protected routes.
    2. **Role-Specific Cleanup:**
       - `student`: Deletes across 26 student-private collections (`learner_profiles`, `learning_states`, `activity_attempts`, `adaptive_recommendations`, `activity_launches`, `reading_sessions`, `speech_reading_analyses`, `tutor_conversations`, `gamification_summaries`, `reward_events`, `progress`, `screening_results`, `prediction_history`, `daily_tasks`, `ai_plans`, `libraries`, `accessibility_preferences`, `user_accessibility_preferences`, `user_language_preferences`, `submissions`, `teacher_notes`, `interventions`, `parent_links`, `parent_invitations`, `parent_requests`, `notifications`, `password_resets`, `email_verifications`), preserving teacher-owned `assignments`, `classrooms`, and global catalogs.
       - `parent`: Deletes `parent_links`, `parent_requests`, preferences, notifications, and security tokens while explicitly preserving child accounts and learning records.
       - `teacher`: Blocks with HTTP `409 Conflict` if enrolled students remain (`classroomJoined == classroomCode`); otherwise deletes classroom, teacher assignments/submissions, notes, interventions, and content audit logs.
       - On failure, marks `deletionState: "failed"` while keeping `disabled: True` so cleanup can be retried idempotently.
    3. **Purge:** Permanently deletes the `db.users` document.

### 1.4 AI Processing, Reading/Speech Analysis & Student Data Flows
- **Three Separate External AI Egress Paths:**
  1. `backend/services/ai_service.py`: Calls Anthropic Claude (`_call_claude`), Google Gemini (`_call_gemini`, `_call_gemini_chat`), and Emergent (`_call_emergent`) for `/api/chat` (indirectly via `chat_reply` or directly), `/api/simplify`, `/api/convert-notes`, `/api/ai-plan/generate`, `/api/ai-plan/check-adapt`, `/api/tasks`, `/api/teacher/lesson-plan`, and `/api/assignments`. Prompts embed student `name`, `readingProfile.type`, `level`, `score`, `flags`, `avgComprehension`, and `docsScanned`.
  2. `backend/routers/chat.py`: Implements its own `_call_gemini` (`chat.py:180-205`) and `_build_personalization` (`chat.py:127-177`), sending `Name`, `Dyslexia profile` (`type`, `level`, `score`), `Strengths`, `Weaknesses`, and `Language` to Gemini Flash. Uses `get_current_user_optional` (works even unauthenticated!).
  3. `backend/services/learning/tutor_service.py` & `tutor_context.py`: V2 Personal AI Tutor sends `displayName` (first name), `learningLevel`, `adaptiveTier`, `strengths`, `practiceAreas`, active passage excerpt, `recentReading`, and `speechSignals` to Gemini (`call_gemini_tutor`) and persists conversation turns to `db.tutor_conversations` (max 20 messages). Falls back to deterministic offline responses if Gemini is unavailable.
- **Speech & Reading Analysis (`backend/routers/v2_reading.py`, `backend/services/learning/speech_analysis.py`):**
  - Client performs STT (Web Speech API) and sends `transcript`, `durationSeconds`, `hesitationCount`, `pauseCount`, and `confidenceSummary` to `POST /api/v2/reading/speech/analyze`.
  - No raw audio is persisted; derived metrics (`wordAccuracy`, `coverageRate`, `omissions`, `insertions`, `substitutions`, `alignmentSummary`, `wordsPerMinute`) are stored in `db.speech_reading_analyses` and `db.reading_sessions`, and trigger `recalibrate_from_activity`.
- **Screening & ML Inference (`backend/routers/screening.py`, `backend/routers/dyslexia_test.py`):**
  - Both `/api/screening` and `/api/dyslexia-test/submit` use `get_current_user_optional`. When authenticated, they persist `screening_results`, update `users.readingProfile`, update `progress`, and recalibrate V2 `learner_profiles`.

### 1.5 Student Data Collections & Ownership Matrix

| Collection | Primary Owner Key | Data Sensitivity | Shared / Exposed To |
|---|---|---|---|
| `users` | `id` | High (PII: name, email, age, school, `readingProfile`) | Self, Teacher (classroom), Parent (active link) |
| `screening_results` | `userId` | Sensitive (cognitive/dyslexia screening responses & scores) | Self (history), Teacher (via `users.readingProfile`) |
| `prediction_history` | `userId` | Sensitive (ML/rule-based prediction logs) | Internal / Audit |
| `learner_profiles` | `learnerId` | Sensitive (domain scores, strengths, practice areas) | Self, Teacher (classroom), Parent (summary/recommendations) |
| `learning_states` | `learnerId` | Medium (ZPD tier, streaks, consecutive passes/failures) | Self, Teacher, Parent (tier/streak) |
| `activity_attempts` | `learnerId` | Medium (task scores, duration, hesitations, hints) | Self, Teacher, Parent (summary) |
| `activity_launches` | `learnerId` | Low–Medium (activity launch telemetry) | Self, Analytics |
| `adaptive_recommendations` | `learnerId` | Medium (generated adaptive recommendations) | Self, Teacher, Parent |
| `reading_sessions` | `learnerId` | Medium (passages read, comprehension scores, answers) | Self, Teacher, Parent (summary) |
| `speech_reading_analyses` | `learnerId` | Sensitive (transcript alignment, omissions/substitutions, WPM) | Self, Teacher (**IDOR bug found**), Parent (aggregate trend only) |
| `tutor_conversations` | `learnerId` | High (free-text child chat turns with AI tutor) | Self ONLY (excluded from Teacher & Parent) |
| `gamification_summaries`, `reward_events` | `learnerId` | Low–Medium (points, badges, streaks) | Self, Teacher, Parent |
| `progress`, `daily_tasks`, `ai_plans` | `userId` | Sensitive (`ai_plans` includes `dyslexiaType`, `level`, tips) | Self, Teacher (`/teacher/student/{id}`) |
| `libraries` | `userId` | Medium–High (user-uploaded/scanned personal text) | Self |
| `submissions` | `studentId` | Medium (assignment answers, scores, feedback) | Self, Teacher |
| `teacher_notes`, `interventions` | `studentId` / `learnerId`, `teacherId` | Sensitive (educator observations & baseline/follow-up) | Teacher (excluded from Parent) |
| `accessibility_preferences`, `user_accessibility_preferences`, `user_language_preferences` | `learnerId` / `userId` | Low–Medium (UI ergonomics & language) | Self |
| `parent_links`, `parent_invitations`, `parent_requests` | `parentId`, `studentId` | High (family relationship & invitation hashes) | Linked Parent, Student, Classroom Teacher |
| `notifications`, `password_resets`, `email_verifications` | `userId` | High (security tokens & alert payloads) | Self |

### 1.6 Existing Frontend Flows & Automated Test Coverage
- **Frontend (`frontend/src/`):**
  - `AuthPages.jsx` (`RegisterPage`) offers `Student`, `Teacher`, `Parent` role buttons and an optional `age` input (`min="5" max="25"`) only for students. Upon signup, `AuthContext.jsx:55-62` stores the JWT immediately and navigates students directly to `/student/screening`.
  - `StudentParentConnectionsModal.jsx` (opened from `StudentProfilePage.jsx`) lets students generate invitation codes and approve/decline parent requests.
  - `ParentDashboard.jsx` & `LinkChildModal.jsx` let parents link via code or request and view child analytics/recommendations.
  - There is currently **no UI** for parental consent, age verification, or `POST /api/auth/delete-account`.
- **Existing Tests (`backend/`):**
  - `test_auth_production.py` (registration, login, password reset, email verification, rate limiting).
  - `test_auth_deletion.py` (15 comprehensive tests for student/parent/teacher deletion, JWT invalidation, failure/retry, isolation).
  - `test_phase11_parent_portal.py` (RBAC, invitation claim, reuse/expiry, direct link request/approval/rejection, revocation, dashboard shielding).
  - `test_parent_seed.py` (idempotent demo seeding of parent-child link).
  - Feature suites (`test_phase2_*` through `test_phase19_*`, `test_full_suite.py`) using `TestClient` and `unittest.mock` / `AsyncMock` `MockDB` fixtures.

---

## 2. Current Security & Privacy Gaps

1. **Zero Parental Consent Enforcement Across Child Data Processing (Critical):**
   - No `parental_consents` collection or consent verification exists. Students can register, complete screening (`POST /api/dyslexia-test/submit`), run speech analysis, chat with AI Tutor/Gemini, and share data with teachers without verified parental consent.
2. **Child Can Self-Approve Parent Links & Bypass Guardianship Verification (Critical):**
   - In `parent_service.py:350`, `approve_link_request` authorizes `user_id == student_id`, and `v2_parent.py:197` lets a student generate an invitation code (`PLC-XXXX-XXXX`) that any newly created `"parent"` account can redeem immediately (`claim_invitation_code`).
   - An invitation code proves only possession of a string shared by a student or teacher; it does **not** verify that the claimant is a legal parent/guardian or even an adult. A child can register a second email as `role: "parent"` and self-link/self-consent.
3. **Cross-Tenant Teacher IDOR in Speech Analysis (`backend/routers/v2_reading.py:330-374` & `speech_analysis.py:410-424`) (High):**
   - In `GET /api/v2/reading/speech/sessions/{session_id}`, when a teacher supplies `student_id` (for a student in their classroom), `is_teacher` is set to `True`. `get_speech_analysis_for_session` then executes `db.speech_reading_analyses.find_one({"sessionId": session_id})` **without filtering by `learnerId = target_learner_id`**. A teacher can pass an enrolled `student_id` in the query string alongside any arbitrary `session_id` from another school/classroom and read another child's speech transcript alignment.
4. **Cross-Tenant Teacher IDOR in AI Tutor Context (`backend/routers/v2_tutor.py:91-101`) (High):**
   - `GET /api/v2/tutor/context?learnerId=<id>` checks `if role != "teacher": raise 403`, but **never verifies that `learnerId` is enrolled in the teacher's classroom**. Any teacher can read any student's `TutorContext` (name, level, strengths, practice areas, reading/speech signals).
5. **Cross-Tenant Teacher Authorization Gap in Parent Request Rejection (`backend/services/parent/parent_service.py:408`) (Medium-High):**
   - Unlike `approve_link_request` (which verifies `student.classroomJoined == teacher_code`), `reject_link_request` only checks `if user_id != student_id and approver_user.get("role") != "teacher"`. Any teacher on the platform can reject any student's pending parent link request if they know the `request_id`.
6. **Non-Atomic Invitation Code Consumption (`backend/services/parent/parent_service.py:192-195`) (Medium):**
   - `claim_invitation_code` reads the invitation (`find_one`) and later runs `update_one({"id": invitation["id"]}, {"$set": {"status": "used", ...}})` without `"status": "active"` in the filter or checking `modified_count == 1`. Concurrent requests with the same code can both create `parent_links` records.
7. **Unauthenticated & Optional-Auth AI / Screening Endpoints (`chat.py`, `simplify.py`, `scan.py`, `screening.py`, `dyslexia_test.py`) (High):**
   - `POST /api/chat`, `POST /api/simplify`, `POST /api/convert-notes`, `POST /api/scan`, `POST /api/screening`, and `POST /api/dyslexia-test/submit` accept unauthenticated requests (`get_current_user_optional` or no auth dependency). When called with a student token, `chat.py` and `ai_service.py` transmit student `name` and clinical-style `readingProfile` attributes directly to Gemini/Claude/Emergent with no consent gate or PII stripping.
8. **SSE Stream Bypasses Token Revocation & Disabled State (`backend/routers/notifications.py:25-30`) (Medium):**
   - `GET /api/notifications/stream?token=JWT` passes the bearer JWT in the URL query string (exposing tokens to proxy/Nginx/browser logs) and only calls `verify_token(token)`, bypassing `disabled`, `deletionState`, and `token_version` revocation checks in `get_current_user`.
9. **Signup Issues Live Token Even When Email Verification Is Required (`backend/routers/auth.py:133, 191-196`) (Medium):**
   - When `REQUIRE_EMAIL_VERIFICATION=true`, `/api/auth/signup` still issues a valid JWT, allowing immediate access to all authenticated APIs before email verification.
10. **Operational Logging & Error Payload Risks (`core/logging_config.py`, `ai_service.py`, `tutor_service.py`, `parent_service.py`) (Medium):**
    - `RedactingFilter` masks `Bearer`, `password`, `secret`, `token`, `apiKey`, and `rawAudio`, but does not mask `email`, child names, reading transcripts, or chat prompts if logged in exception handlers or upstream API error bodies (`resp.text[:500]` in `ai_service.py:435`, `resp.text[:200]` in `tutor_service.py:698`).

---

## 3. Recommended Database Schema

To align with existing V2 collections (`parent_links`, `parent_invitations`, `learner_profiles`, `users`), DyslexAid V2 uses **camelCase** field names, UUID v4 string identifiers (`id` / `consentId`), and integer UTC epoch timestamps (`int(time.time())`).

### 3.1 Primary Collection: `parental_consents`

Stores the authoritative consent state per `(studentId, parentId, consentScope)` or active consent lifecycle record, separating **legal/verifiable data-processing consent** from **dashboard visibility (`parent_links`)**.

```json
{
  "_id": "ObjectId(...)",
  "consentId": "uuid-v4-string",
  "studentId": "uuid-v4-student-id",
  "parentId": "uuid-v4-parent-id-or-null-until-claimed",
  "parentEmail": "parent@example.com",
  "relationship": "mother | father | legal_guardian | parent",
  "status": "pending_parent_identity | pending_verification | pending_grant | active | withdrawn | rejected | expired | revoked_by_deletion",
  "consentVersion": "2026.1",
  "processingPurposes": {
    "coreLearningAccount": true,
    "dyslexiaScreeningAndProfiling": true,
    "adaptiveLearningAndProgress": true,
    "speechAndReadingAnalysis": true,
    "thirdPartyAiTutorAndGemini": false,
    "teacherClassroomSharing": true
  },
  "verificationMethod": "none | email_otp | signed_declaration_plus_email | digilocker_id_token | school_verified_guardian | admin_override",
  "verificationLevel": "unverified | email_verified | id_verified | school_attested",
  "verificationEvidenceRef": {
    "provider": "email_otp | digilocker | school_register",
    "tokenHash": "sha256-hex-digest-or-null",
    "verifiedEmail": "parent@example.com",
    "verifiedAt": 1796550000,
    "attestationRef": "opaque-reference-no-raw-id-stored"
  },
  "parentDeclarationAccepted": true,
  "parentDeclarationTextHash": "sha256-of-exact-notice-and-declaration-shown",
  "noticeLanguage": "en",
  "requestedBy": "student | parent | teacher | system_migration",
  "requestedByUserId": "uuid-v4",
  "requestedAt": 1796540000,
  "expiresAt": 1797144800,
  "grantedAt": 1796550000,
  "withdrawnAt": null,
  "withdrawnBy": null,
  "withdrawalReason": null,
  "renewedFromConsentId": null,
  "supersededByConsentId": null,
  "createdAt": 1796540000,
  "updatedAt": 1796550000
}
```

#### Design Rationale & Field Choices
- **`consentId` vs `_id`**: Matches `sessionId`, `analysisId`, `conversationId`, `interventionId` patterns in `database.py`.
- **`parentId` nullable before claim**: When a student (or teacher) initiates a consent request by providing a parent email, `parentId` may be `null` until the parent signs in/registers and completes verification. Upon claim, `parentId` is bound atomically.
- **Granular `processingPurposes` map**: Supports purpose limitation and granular consent (e.g., allowing core reading practice and offline adaptive tasks even if `thirdPartyAiTutorAndGemini` is `false`, rather than forcing an all-or-nothing binary gate).
- **`verificationMethod` + `verificationEvidenceRef`**: Never stores raw Aadhaar/government ID numbers or raw OTPs/tokens — only cryptographic hashes or opaque provider verification references.
- **`consentVersion` + `parentDeclarationTextHash`**: Proves *which* privacy notice and consent version the guardian agreed to, enabling clean re-consent prompts when policies or AI processors change.
- **Immutable History via Supersession (`renewedFromConsentId` / `supersededByConsentId`)**: Updates or renewals create a new consent version or append an audit event rather than silently mutating historical consent proof.

#### Recommended Indexes on `parental_consents`
- `consentId` (`unique=True`)
- `(studentId, status)` — fast runtime enforcement lookup on every student request
- `(parentId, studentId, status)` — fast parent consent management & dashboard gating
- **Partial unique index** preventing duplicate active or in-flight consents for the same `(studentId, parentId)` pair:
  - `unique=True, partialFilterExpression={"status": {"$in": ["active", "pending_verification", "pending_grant"]}, "parentId": {"$type": "string"}}`
- `(parentEmail, status)` — for matching email-invited parents
- `expiresAt` — for scheduled/lazy expiration of uncompleted requests

### 3.2 Immutable Audit Trail Collection: `consent_audit_logs`

Matches `content_audit_logs` (`database.py:256`) so every state transition is non-repudiable and auditable even if a consent is later withdrawn or renewed (and scrubbed/anonymized on account deletion per retention rules):
```json
{
  "id": "uuid-v4",
  "consentId": "uuid-v4",
  "studentId": "uuid-v4",
  "parentId": "uuid-v4-or-null",
  "actorUserId": "uuid-v4",
  "actorRole": "student | parent | teacher | system",
  "action": "REQUESTED | VERIFICATION_SENT | VERIFIED | GRANTED | DENIED | WITHDRAWN | EXPIRED | RENEWED | PURGED_ON_DELETION",
  "previousStatus": "pending_grant",
  "newStatus": "active",
  "consentVersion": "2026.1",
  "purposesSnapshot": { "coreLearningAccount": true, "thirdPartyAiTutorAndGemini": true },
  "verificationMethod": "email_otp",
  "ipHash": "hmac-sha256-of-ip",
  "userAgentSummary": "truncated-ua",
  "createdAt": 1796550000
}
```
- **Indexes:** `(consentId, createdAt: -1)`, `(studentId, createdAt: -1)`, `(parentId, createdAt: -1)`.

### 3.3 Minimal Additive Fields on Existing Collections
- **`db.users` (backward compatible):**
  - `ageGroup`: `"minor" | "adult" | "unknown"` (derived/recorded without assuming a hard-coded legal cutoff; see Section 11).
  - `consentStatus`: `"not_required" | "pending" | "active" | "withdrawn" | "expired"` (cached read-projection synchronized from `parental_consents`; **never** trusted alone for sensitive operations without verifying `parental_consents` or a short-TTL verified cache).
  - `activeConsentId`: `Optional[str]`
  - `parentVerified`: `bool` (for `role == "parent"`, tracks whether adult/guardian identity verification has been completed).
- **`db.parent_links`:**
  - `consentId`: `Optional[str]` linking dashboard visibility to an active `parental_consents` record, so withdrawing consent can optionally suspend or scope parent dashboard access and vice versa.

> **Phase 2B Implementation Refinement (2026-12-24):** See `docs/PHASE_2B_CONSENT_DATA_MODEL.md`. Phase 2B models one `parental_consents` document per `(studentId, parentId, purpose)` lifecycle version (backed by partial unique index `uniq_active_student_parent_purpose` on `status in ["pending", "granted"]`) with an explicit 5-state lifecycle (`pending`, `granted`, `denied`, `withdrawn`, `expired`) and orthogonal verification fields (`verificationStatus`, `verificationLevel`, `verificationMethod`, `legalGuardianVerified`). Consent enforcement remains disabled (`V2_PARENTAL_CONSENT_MODE="off"`) pending Phases 2C–2E.

---

## 4. API Endpoint Design

All new endpoints live under `/api/v2/consent` (guarded by feature flag `V2_PARENTAL_CONSENT` / enforcement mode in `core/config.py`), preserving all existing `/api/v2/parent/*` routes while integrating consent checks cleanly.

| Method & Path | Caller Role | Purpose | Key Validations & Security Controls |
|---|---|---|---|
| `POST /api/v2/consent/requests` | `student`, `teacher` (enrolled), or `parent` | Initiate a parental consent request (`parentEmail`, `relationship`, `requestedPurposes`, `consentVersion`) | Rate-limited; student **cannot** specify their own email as `parentEmail`; teacher must own student's `classroomJoined`; expires in 7 days (`expiresAt`); prevents duplicate pending/active requests (`409`). |
| `POST /api/v2/consent/{consent_id}/verification/start` | `parent` (or verified token holder) | Trigger parent/guardian identity verification challenge (e.g., email OTP, DigiLocker OAuth/token, or school attestation review) | Requires authenticated `role == "parent"` (and `parentEmail` match if bound); enforces email verification; rate-limited (5/15m). |
| `POST /api/v2/consent/{consent_id}/verification/confirm` | `parent` | Confirm verification challenge (e.g., OTP code or verification callback payload) | Atomic single-use token consumption (`find_one_and_update` / `update_one` with `used: false`), lockout after 5 wrong OTP attempts. |
| `POST /api/v2/consent/{consent_id}/grant` | `parent` | Explicitly grant consent for selected `processingPurposes` and accept `parentDeclarationAccepted` | **Strictly `require_parent`** (students receive `403`); rejects if `verificationLevel == "unverified"` or request `expired`; rejects if `parentId` matches `studentId` or `parentEmail == student.email`; atomically activates `parental_consents` and optionally activates `parent_links`. |
| `POST /api/v2/consent/{consent_id}/reject` | `parent` | Decline a pending consent request | `require_parent`; sets `status: "rejected"`; notifies student; blocks data-processing scopes requiring consent. |
| `GET /api/v2/consent/status` | `student` | Student checks own current consent status, active purposes, and pending requests | Derives `studentId` strictly from `current_user["id"]`; never exposes parent verification secrets. |
| `GET /api/v2/consent/parent/children` | `parent` | Parent lists all children with consent status (pending, active, withdrawn, expired) | `require_parent`; scoped strictly to `parentId == current_user["id"]` (or verified `parentEmail` for pending claims). |
| `GET /api/v2/consent/parent/children/{student_id}` | `parent` | Detailed consent & purpose status for one linked/pending child | `require_parent`; verifies `parentId` ownership on consent record. |
| `POST /api/v2/consent/{consent_id}/withdraw` | `parent` (or admin/support) | Withdraw consent (either full withdrawal or granular revocation of specific purposes like `thirdPartyAiTutorAndGemini`) | `require_parent` + ownership check (`consent.parentId == parent["id"]`); **immediately** sets `status: "withdrawn"` (or updates `processingPurposes`), logs audit entry, syncs `users.consentStatus`, and triggers downstream processing block. |
| `POST /api/v2/consent/{consent_id}/renew` | `parent` | Renew expiring consent or accept updated `consentVersion` | `require_parent` + active/expired ownership + verification freshness check; creates new consent record with `renewedFromConsentId` and marks prior record `superseded`. |
| `GET /api/v2/consent/notice` | Public / Authenticated | Retrieve localized (`en`, `hi`, `mr`) plain-language privacy notice, data categories, third-party processors (Gemini/Claude), and `consentVersion` | Ensures frontend and backend hash match (`parentDeclarationTextHash`). |

### Legacy Parent-Linking Endpoint Hardening (Required Alongside New Endpoints)
- `POST /api/v2/parent/student/requests/{request_id}/approve`: When the student is flagged as requiring parental consent, **disallow student self-approval** (`user_id == student_id` must not convert a link into a substitute for verified parental consent). Separate *dashboard link visibility* from *legal consent*, or require verified adult guardian confirmation.
- `POST /api/v2/parent/invitations/generate` & `claim-code`: Keep for classroom/family onboarding **only if** redeeming a code creates a `pending_verification` / `pending_grant` consent step rather than bypassing guardian identity verification.

---

## 5. Consent Lifecycle Architecture & Diagrams

### 5.1 State Machine Diagram

```mermaid
stateDiagram-v2
    [*] --> pending_verification : Request Initiated
    pending_verification --> pending_grant : Guardian Identity Verified
    pending_verification --> expired : TTL Elapsed
    pending_verification --> rejected : Guardian Declines

    pending_grant --> active : Guardian Grants Purpose(s)
    pending_grant --> rejected : Guardian Declines
    pending_grant --> expired : TTL Elapsed

    active --> active : Granular Purpose Update / Version Renewal (new record supersedes)
    active --> withdrawn : Guardian Withdraws Consent
    active --> expired : Consent Term Elapsed (if time-bound)
    active --> revoked_by_deletion : Student or Parent Account Deleted

    withdrawn --> pending_grant : Guardian Re-initiates & Verifies
    expired --> pending_verification : New Request Initiated
    rejected --> pending_verification : New Request Initiated
```

### 5.2 End-to-End Lifecycle Operations (10 Scenarios)

1. **Consent Request Initiated:**
   - Triggered during student onboarding (if minor/consent-required) or from Student Settings / Parent Portal.
   - Server validates `parentEmail != student.email`, generates a single-use verification token (hashed via SHA-256), sets `expiresAt = now + 7 days`, writes `parental_consents` (`status: "pending_verification"`), writes `consent_audit_logs`, and emails the parent via `EmailService`.
2. **Parent/Guardian Identity Verification:**
   - Parent signs in or registers with `role: "parent"` and verifies email (`REQUIRE_EMAIL_VERIFICATION` enforced for parent consent actions).
   - Parent completes a verification challenge (`verificationMethod`), such as email OTP + adult declaration, DigiLocker/OIDC age-and-identity assertion (if enabled), or school-verified guardian attestation.
   - Prevents a child from using a throwaway email without guardian verification (exact VPC sufficiency must be confirmed in Legal Review, Section 11).
3. **Parent–Child Relationship Verification:**
   - Relationship cannot rely solely on a student-generated code. Combine:
     - Confirmation of student identifier (classroom code + teacher roster confirmation, or student-initiated invite to parent's verified email, or school-attested parent email on file) **plus**
     - Authenticated `role == "parent"` session **plus**
     - Explicit confirmation of child's name/school and relationship (`mother | father | legal_guardian`) in the consent screen.
   - Rejects any attempt where `parentId == studentId` or `parent.email == student.email`.
4. **Consent Granted:**
   - Only `require_parent` with `verificationLevel != "unverified"` can call `POST /api/v2/consent/{consent_id}/grant`.
   - Backend validates `consentVersion`, `parentDeclarationAccepted == True`, non-expired `expiresAt`, and atomically transitions `status` to `"active"` using `update_one({"consentId": ..., "status": {"$in": ["pending_grant", "pending_verification"]}}, ...)`.
   - Updates `users.consentStatus = "active"` and `users.activeConsentId`, appends `GRANTED` to `consent_audit_logs`, and activates `parent_links` if requested.
5. **Consent Status Checked:**
   - Every protected student, teacher, and parent endpoint invokes a centralized backend dependency (`require_consent(purpose=...)`) that checks `parental_consents` (with short-lived request-scoped or 30s invalidated cache) rather than trusting client flags.
6. **Consent Withdrawn:**
   - Parent calls `POST /api/v2/consent/{consent_id}/withdraw` (full or per-purpose).
   - Backend immediately sets `status: "withdrawn"`, `withdrawnAt: now`, updates `users.consentStatus = "withdrawn"`, logs `WITHDRAWN` to `consent_audit_logs`, and **immediately blocks** further AI/profiling/analytics processing for the withdrawn purposes on the next API call.
   - Optionally triggers data-deletion request workflow or marks `tutor_conversations` / `screening_results` as restricted/queued for erasure per policy.
7. **Consent Renewed or Updated:**
   - When `consentVersion` changes (e.g., new third-party AI model/processor added) or an annual renewal period elapses, `status` transitions to `"expired"` (or a `renewalRequired: true` flag is raised for non-essential purposes).
   - Parent reviews the updated notice and grants a new `parental_consents` document (`renewedFromConsentId` pointing to the prior ID), marking the prior document `supersededByConsentId`.
8. **Parent Account Deletion:**
   - Preserves existing guarantee in `account_deletion_service.py`: **never** deletes child accounts or child learning history.
   - In `_cleanup_parent_records`:
     - Marks `parental_consents` where `parentId == parent_id` and `status == "active"` as `status: "revoked_by_deletion"` (or `"withdrawn"` if parent explicitly chose withdrawal-and-deletion) and nulls PII (`parentEmail`) on deleted parent links/requests.
     - Sets child's `users.consentStatus = "pending"` (or `"withdrawn"`), placing the child account into consent-restricted mode until another verified parent/guardian grants consent (or child completes verified age re-check).
     - Retains anonymized/pseudonymized `consent_audit_logs` only if legally mandated for proof of past consent (see Legal Review, Section 11).
9. **Student Account Deletion:**
   - In `_cleanup_student_records`:
     - Deletes or tombstones all `parental_consents` where `studentId == student_id` (and notifies linked parents that the child's account and data were deleted).
     - Retains only non-identifying audit proof if legally required (removing student name/email and linking only to an irreversible hash or purged tombstone per legal counsel guidance).
10. **Expired, Rejected, or Revoked Consent Handling:**
    - If `expiresAt < now` while in `pending_*`, lazily transition to `expired` and return HTTP `403` (`code: "CONSENT_EXPIRED"`) on consent-gated endpoints.
    - If `rejected` or `withdrawn`, fail closed: return HTTP `403` (`code: "CONSENT_WITHDRAWN"` / `"CONSENT_REJECTED"`), skip any background Gemini/Claude calls, and disable teacher analytics drill-downs / parent data sharing for that student until re-consented.

### 5.3 Sequence Diagram: Consent Grant & Runtime Enforcement

```mermaid
sequenceDiagram
    autonumber
    actor Student
    actor Parent
    participant FE as React SPA
    participant API as FastAPI Backend
    participant Guard as ConsentGuard
    participant DB as MongoDB
    participant Gemini as External AI (Gemini/Claude)

    Student->>FE: Registers (role=student)
    FE->>API: POST /api/auth/signup
    API->>DB: Insert user (consentStatus='pending')
    API-->>FE: Token + consentRequired=true

    Student->>FE: Enters Parent Email
    FE->>API: POST /api/v2/consent/requests
    API->>DB: Insert parental_consents (status='pending_verification')
    API->>Parent: Send verification email (OTP / link)

    Student->>FE: Attempts AI Tutor Chat
    FE->>API: POST /api/v2/tutor/chat
    API->>Guard: require_consent('thirdPartyAiTutorAndGemini')
    Guard->>DB: Query parental_consents (studentId, status='active')
    Guard-->>API: None -> HTTP 403 CONSENT_REQUIRED
    API-->>FE: 403 {code: 'CONSENT_REQUIRED'}

    Parent->>FE: Signs in (role=parent) & verifies email/OTP
    FE->>API: POST /api/v2/consent/{id}/verification/confirm
    API->>DB: Update status='pending_grant', verificationLevel='email_verified'
    Parent->>FE: Reviews purposes & submits Grant
    FE->>API: POST /api/v2/consent/{id}/grant
    API->>DB: Update status='active', log consent_audit_logs
    API-->>FE: 200 OK (Consent Active)

    Student->>FE: Retries AI Tutor Chat
    FE->>API: POST /api/v2/tutor/chat
    API->>Guard: require_consent('thirdPartyAiTutorAndGemini')
    Guard->>DB: Active consent & purpose=true
    API->>Gemini: Pseudonymized prompt (no full name/email)
    Gemini-->>API: Educational reply
    API-->>FE: 200 TutorResponse
```

---

## 6. Backend Enforcement & Data-Processing Protection

Frontend checks are purely UX conveniences; **every** data-processing and AI egress path must enforce consent server-side.

### 6.1 Centralized Consent Enforcement Architecture

Introduce a single service/dependency module (e.g., `backend/services/consent/consent_guard.py` + `require_consent(purpose: str)` FastAPI dependency):

```python
# Conceptual enforcement contract (design only)
require_consent(purpose: ConsentPurpose) -> Depends(...)
```
- **Fail-Closed Default:** When enforcement is enabled, if `parental_consents` has no `status == "active"` document for `student_id`, or `expiresAt` has passed, or `processingPurposes[purpose]` is not `True`, raise `HTTPException(status_code=403, detail={"code": "PARENTAL_CONSENT_REQUIRED", "purpose": purpose, "consentStatus": status})`.
- **Single AI Egress Gateway:** Consolidate `backend/routers/chat.py:_call_gemini`, `backend/services/learning/tutor_service.py:call_gemini_tutor`, and `backend/services/ai_service.py:_call_ai` behind a shared policy wrapper that:
  1. Verifies `thirdPartyAiTutorAndGemini` consent (for student-initiated or student-personalized calls).
  2. Strips direct PII (`email`, full `name`, `schoolName`) before sending prompts to Gemini/Claude/Emergent — using a non-identifying pseudonym (e.g., `"Learner"`) and sanitized pedagogical tier/preferences only.
  3. Falls back safely to deterministic offline logic (`offline_simplifier.py`, `generate_offline_fallback`) if configured, or rejects with `403` when personalization/profiling itself lacks consent.

### 6.2 Feature-by-Feature Backend Enforcement Matrix

| Feature / Flow | Backend Files & Endpoints | Student Data Processed | Required Consent Purpose(s) | Recommended Backend Enforcement |
|---|---|---|---|---|
| **V2 Personal AI Tutor** | `routers/v2_tutor.py` (`/chat`, `/context`, `/history`), `tutor_service.py`, `tutor_context.py` | First name, learning level, adaptive tier, passage excerpt, reading & speech signals, chat history (`db.tutor_conversations`), **Gemini API** | `thirdPartyAiTutorAndGemini`, `coreLearningAccount` | Gate `/chat`, `/context`, `/history` with `require_consent("thirdPartyAiTutorAndGemini")`. Fix teacher classroom check on `/context?learnerId=...`. Strip `displayName` from Gemini prompt. |
| **V1 AI Chat Assistant** | `routers/chat.py` (`POST /api/chat`) | `name`, `readingProfile` (`type`, `level`, `score`, `strengths`, `weaknesses`, `domain_scores`), chat history, **Gemini API** | `thirdPartyAiTutorAndGemini` | Replace `get_current_user_optional` with `get_current_user` (or block profile personalization & require consent for authenticated students). Never inject student `name` or `readingProfile` into Gemini without active consent. |
| **Text Simplification & Notes Conversion** | `routers/simplify.py` (`/simplify`, `/convert-notes`), `services/ai_service.py` | User-submitted text + `readingProfile` (`type`, `active_profiles`), **Claude / Gemini / Emergent** | `thirdPartyAiTutorAndGemini` (for external AI); `coreLearningAccount` (for offline/personalization) | Require authentication; if `thirdPartyAiTutorAndGemini` consent is absent, either deny external AI call or route strictly to `offline_simplifier.py` without sending text to external LLMs. |
| **OCR Document Scan** | `routers/scan.py` (`POST /api/scan`) | Uploaded images/PDFs (`uploads/scan_*`) | `coreLearningAccount` | Add `get_current_user` + `require_consent("coreLearningAccount")` (teachers exempted via role). |
| **Dyslexia Screening & ML Scoring** | `routers/screening.py` (`/screening`), `routers/dyslexia_test.py` (`/submit`, `/history`), `ai_model/train_model.py` | Answers, response times, `studentAge`, cognitive domain scores, ML prediction (`screening_results`, `prediction_history`, `users.readingProfile`, `learner_profiles`) | `dyslexiaScreeningAndProfiling` | Require authentication (`get_current_user`) + `require_consent("dyslexiaScreeningAndProfiling")` before persisting or computing personalized screening profiles. |
| **Adaptive Learning & Recommendations** | `routers/v2_learning.py`, `routers/v2_learner.py`, `routers/v2_learning_recommendations.py`, `routers/v2_personalized_content.py`, `routers/ai_plan.py`, `routers/daily_tasks.py` | `learner_profiles`, `learning_states`, `activity_attempts`, `adaptive_recommendations`, `ai_plans`, `daily_tasks`, **Gemini/Claude** (`ai_plan`, `daily_tasks`) | `adaptiveLearningAndProgress` (+ `thirdPartyAiTutorAndGemini` for AI plan/task generation) | Gate student routes with `require_consent("adaptiveLearningAndProgress")`; gate AI-backed `/ai-plan/generate`, `/check-adapt`, and AI `/tasks` generation with `thirdPartyAiTutorAndGemini` (falling back to rule-based plans/tasks only if consented for `adaptiveLearningAndProgress`). |
| **Reading Coach & Speech Analysis** | `routers/v2_reading.py` (`/session/start`, `/session/complete`, `/sessions`, `/stats`, `/speech/analyze`, `/speech/sessions/{id}`) | Reading passages, comprehension answers, speech transcripts, WPM, accuracy, omissions/substitutions (`reading_sessions`, `speech_reading_analyses`) | `speechAndReadingAnalysis`, `adaptiveLearningAndProgress` | Gate `/session/*` and `/speech/analyze` with `require_consent("speechAndReadingAnalysis")`. Fix teacher `learnerId` filter in `get_speech_analysis_for_session` so teachers cannot read arbitrary `session_id`s across students/schools. |
| **Learning Progress & Insights** | `routers/progress.py`, `routers/v2_learning_insights.py` | `progress`, comprehension scores, streaks, mastered words, domain trends | `adaptiveLearningAndProgress` | Gate write/read endpoints with `require_consent("adaptiveLearningAndProgress")`. |
| **Gamification** | `routers/v2_gamification.py` | Points, streaks, badges, reward ledger (`gamification_summaries`, `reward_events`) | `adaptiveLearningAndProgress` | Gate `/claim-event` and profile writes with `require_consent("adaptiveLearningAndProgress")` (note: keep gamification strictly non-competitive and non-manipulative; no behavioral ad tracking). |
| **Teacher Dashboards, Analytics & Interventions** | `routers/teacher.py`, `routers/classroom.py`, `routers/assignments.py`, `routers/v2_teacher_analytics.py`, `routers/v2_intervention.py`, `routers/v2_learning_insights.py` | Student roster, `readingProfile`, `learner_profiles`, progress, submissions, `interventions`, `teacher_notes`, Gemini `lesson-plan` | `teacherClassroomSharing` (plus `thirdPartyAiTutorAndGemini` if student profile is sent to Gemini in `/teacher/lesson-plan`) | Exclude students whose `teacherClassroomSharing` consent is `withdrawn`/`pending`/`expired` from teacher drill-downs and cohort aggregations (or show anonymized/consent-paused indicator). Enforce classroom check on `reject_link_request` and `v2_tutor/context`. |
| **Parent Dashboards** | `routers/v2_parent.py`, `v2_learning_insights.py`, `v2_learning_recommendations.py`, `v2_personalized_content.py` | Linked child metrics, reading summaries, trends, home activities | Active `parent_links` **AND** active `parental_consents` | Require both active `parent_links` and verified `parental_consents`; if consent is withdrawn, immediately return `403` on child progress endpoints. |
| **Analytics & Operational Logs** | `core/logging_config.py` (`RequestObservabilityMiddleware`, `RedactingFilter`), service loggers | Request paths, `X-Request-ID`, `user_id`, error messages, upstream HTTP responses | Security/Audit minimization | Extend `RedactingFilter` to redact emails, student names, JWT query parameters, and AI prompt/response bodies; sanitize upstream Gemini/Claude error truncation (`resp.text`) so echoed prompt snippets never hit logs. Fix `/api/notifications/stream` to avoid JWT in URL query string or use short-lived single-use SSE ticket + `get_current_user` checks. |

---

## 7. Frontend Changes Required

1. **Registration & Onboarding (`frontend/src/pages/auth/AuthPages.jsx`, `AuthContext.jsx`, `App.jsx`):**
   - Collect student age/age-band during student registration (subject to legal confirmation of required threshold) and clearly display whether parental/guardian consent is required before accessing learning, screening, or AI features.
   - When `requiresVerification` is true, route users to a dedicated "Verify Email" pending state instead of immediately dropping them into `/student/screening` with an active session.
   - Add a `ProtectedRoute` consent gate (e.g., `ConsentRequiredPage` at `/student/consent-pending`) that allows students to view/manage their pending consent request (enter/update parent email, resend request, or read accessibility settings) while blocking screening, AI Tutor, Reading Coach, and Chat until consent is `active`.
2. **Parent Portal Consent Center (`frontend/src/features/parent/ParentDashboard.jsx`, `LinkChildModal.jsx`):**
   - Replace/augment the current instant-link UX with a two-step **Guardian Verification & Consent Review** modal:
     - Displays localized plain-language privacy notice (`GET /api/v2/consent/notice`).
     - Walks parent through verification (e.g., email verification + OTP / attestation step).
     - Provides purpose-level toggles (Core Learning, Screening & Profile, Reading & Speech Analysis, Third-Party AI Tutor/Gemini, Teacher Classroom Sharing) with explicit non-clinical disclaimers.
     - Adds "Manage Consent & Permissions" and "Withdraw Consent" actions per linked child on `ParentDashboard.jsx`, plus a clear "Re-consent Required" banner when `consentVersion` updates.
3. **Student Connections & Settings (`StudentParentConnectionsModal.jsx`, `SettingsPage.jsx`):**
   - Update `StudentParentConnectionsModal.jsx` so students see **read-only** verified consent status (which parent holds active consent and which features are enabled) and can *request* parent linking/consent, without being able to self-approve parental consent.
   - Wire a safe "Delete Account" workflow in `SettingsPage.jsx` (and Parent Dashboard settings) to the existing `POST /api/auth/delete-account` endpoint with password re-entry and `"DELETE_MY_ACCOUNT"` confirmation, clarifying that deleting a parent account never deletes the child's account.
4. **Graceful Feature Degradation When Consent Is Withdrawn/Partial (`TutorPage.jsx`, `ReadingCoachPage.jsx`, `ChatPage.jsx`, `ScreeningTest.jsx`):**
   - Handle HTTP `403` (`code: "PARENTAL_CONSENT_REQUIRED"` / `"CONSENT_WITHDRAWN"`) globally in `frontend/src/api/client.js` or feature hooks (`useTutor.js`, `useReadingCoach.js`, `useLearnerProfile.js`) with calm, dyslexia-friendly explanations rather than generic server error toasts.
5. **Notifications Stream Security (`frontend/src/api/client.js`, `NotifContext.jsx`):**
   - Replace `?token=${token}` in `notifAPI.streamUrl()` with either `fetch`-based SSE (`Authorization` header) or a short-lived single-use SSE stream ticket endpoint so JWTs are never placed in URLs.

---

## 8. Migration & Rollout Strategy

To guarantee zero regressions for existing V1/V2 functionality, demo accounts, and the 451+ backend tests:

1. **Feature-Flagged Phased Enforcement (`core/config.py`):**
   - Add `V2_PARENTAL_CONSENT_MODE: str = "off"` (`"off" | "audit" | "new_users" | "enforce_all"`), defaulting safely during transition until all phases and legal sign-off are complete:
     - `off`: Consent endpoints available for testing; existing flows unaffected.
     - `audit`: `require_consent` logs missing consent warnings (no PII) without blocking requests — validates coverage across all endpoints.
     - `new_users`: Enforces verified parental consent for accounts created after rollout cutoff timestamp (`CONSENT_ENFORCEMENT_EPOCH`).
     - `enforce_all`: Enforces consent for all minor/consent-subject student accounts, prompting legacy accounts via a grace-period banner before restricting processing.
2. **Existing Users & Demo Accounts (`backend/database/database.py`):**
   - Update `_seed_demo_data()` idempotently to seed an `active` `parental_consents` record for the demo parent (`parent@demo.school` -> `aarav@demo.school`) and explicit `consentStatus` / `isDemo: true` handling for demo student accounts (`priya`, `ravi`, `sneha`) so local QA and `test_parent_seed.py` continue to work deterministically.
   - For existing real student accounts created prior to Milestone 2, avoid silent retroactive consent fabrication: mark `consentStatus: "grace_period_pending"` (subject to legal counsel review of grandfathering vs immediate re-consent) and notify linked parents/students to complete verification within a defined window.
3. **Zero Breaking Changes to Existing Schemas:**
   - All new fields on `users` and `parent_links` are additive and optional; existing V1/V2 responses remain backward compatible.

---

## 9. Test Strategy

Extend the backend suite (following `test_auth_deletion.py` and `test_phase11_parent_portal.py` using `unittest.IsolatedAsyncioTestCase`, `FastAPI TestClient`, and isolated `MockDB`) plus frontend integration checks across all 10 required scenarios:

1. **Consent Grant:**
   - Verified parent grants consent -> `status` transitions to `active`, `grantedAt` set, `consent_audit_logs` records `GRANTED`, `users.consentStatus` updated, gated features become accessible (`200`).
2. **Consent Withdrawal:**
   - Linked parent withdraws full consent or disables `thirdPartyAiTutorAndGemini` -> immediate `status: "withdrawn"` (or purpose `False`), next AI Tutor/Chat/Screening/Parent-dashboard call fails closed with `403`, audit entry created.
   - Verify another parent/student cannot withdraw someone else's consent (`403`).
3. **Parent Verification:**
   - Unverified parent account (`verificationLevel == "unverified"`) cannot grant consent (`403`).
   - Invalid/expired/reused OTP or verification token rejected (`400`); brute-force attempts rate-limited (`429`).
4. **Unauthorized Access & Self-Approval Prevention:**
   - Student attempting to call `/grant`, `/withdraw`, or `/verification/confirm` receives `403`.
   - Student entering their own email as `parentEmail`, or a parent account with `parentId == studentId` / matching email, is rejected (`400`/`403`).
   - Teacher attempting to grant/withdraw consent or approve link on behalf of a parent without verified guardian flow is rejected (`403`).
   - Unauthenticated requests to `/api/v2/consent/*` and hardened AI/screening routes return `401`.
5. **Student Data Isolation (Including IDOR Fixes):**
   - Teacher in Classroom A cannot read `/api/v2/tutor/context?learnerId=<student_in_B>` (`403`/`404`).
   - Teacher in Classroom A passing enrolled `student_id` + unowned `session_id` to `/api/v2/reading/speech/sessions/{session_id}` receives `404`/`403` (cannot leak another student's speech analysis).
   - Teacher from Classroom B cannot reject a pending parent request for Classroom A (`403`).
   - Parent A cannot view or manage consent/dashboard for Student B (`403`).
6. **Consent Expiration:**
   - Pending consent request past `expiresAt` transitions to `expired` on access and cannot be granted (`400`/`403`).
   - Expired active consent (if time-bound) blocks AI/profiling routes with `403 CONSENT_EXPIRED` until renewed.
7. **Duplicate Requests & Race Conditions:**
   - Re-submitting a consent request for the same `(studentId, parentEmail)` while `pending_*` or `active` returns `409 Conflict` (or idempotently resends verification without creating duplicate DB rows).
   - Concurrent `claim-code` or `grant` calls cannot create duplicate active `parent_links` or `parental_consents` records.
8. **Account Deletion Interaction:**
   - **Parent deletion:** Marks parent's `parental_consents` as `revoked_by_deletion`, sets child `consentStatus` back to restricted (`pending`/`withdrawn`), **preserves** child's `users` and learning data (`learner_profiles`, `reading_sessions`, etc.), and invalidates parent JWTs immediately.
   - **Student deletion:** Cleans up student's `parental_consents` records across all collections alongside the existing 26-collection cascade, preserves global curriculum and teacher assignments.
9. **AI Processing Without Required Consent:**
   - Student with `pending`, `withdrawn`, `rejected`, or `expired` consent calling `POST /api/v2/tutor/chat`, `POST /api/chat`, `POST /api/ai-plan/generate`, `POST /api/dyslexia-test/submit`, `POST /api/v2/reading/speech/analyze`, or `GET /api/tasks` is blocked (`403`) before any external Gemini/Claude/Emergent HTTP client call is invoked (assert `mock_httpx.post.assert_not_called()`).
   - When consented, verify outgoing Gemini/Claude payloads omit student email and full name.
10. **Retry & Recovery Behavior:**
    - Simulated DB failure mid-way through consent withdrawal or account deletion keeps safe fail-closed state (`withdrawn` / `disabled: True`), logs zero PII, and allows idempotent retry without corrupting `parental_consents` or `consent_audit_logs`.

---

## 10. Phased Implementation Roadmap

| Phase | Scope & Deliverables | Dependencies | Exit Criteria |
|---|---|---|---|
| **Phase 2A: Security & IDOR Remediation** | Fix `v2_reading.py`/`speech_analysis.py` teacher `sessionId` IDOR; fix `v2_tutor.py` `/context` classroom check; fix `parent_service.py` `reject_link_request` classroom check and atomic `claim_invitation_code`; harden `notifications.py` SSE auth; remove optional-auth bypasses on student-data endpoints. | None | All existing 451+ tests pass + regression tests for all 5 security fixes pass. |
| **Phase 2B: Consent Data Model & Core Service** | Create `parental_consents` and `consent_audit_logs` indexes in `database.py`; implement `consent_service.py` (state machine, email OTP/verification flow, atomic transitions, audit logging, deletion hooks in `account_deletion_service.py`). | Phase 2A | Unit & integration tests for all 10 lifecycle transitions pass with `V2_PARENTAL_CONSENT_MODE=off/audit`. |
| **Phase 2C: Consent API & Centralized Guard** | Implement `/api/v2/consent/*` router; implement `require_consent(purpose)` dependency; unify AI egress (`ai_service.py`, `chat.py`, `tutor_service.py`) under consent + PII-minimization wrapper; extend `RedactingFilter` in `logging_config.py`. | Phase 2B | Zero Gemini/Claude calls occur without active consent in tests; all AI/analysis/dashboard routes gated. |
| **Phase 2D: Frontend Consent & Account UX** | Update `AuthPages.jsx`, `AuthContext.jsx`, `App.jsx`, `ParentDashboard.jsx`, `LinkChildModal.jsx`, `StudentParentConnectionsModal.jsx`, `SettingsPage.jsx`; add Consent Notice, Guardian Verification, Purpose Toggles, Consent Withdrawal, and Account Deletion UI. | Phase 2C | Frontend lint, build, and end-to-end UX flows verified across Student, Parent, and Teacher roles. |
| **Phase 2E: Migration, Legal Sign-off & Rollout** | Seed demo consent records; run `audit` mode telemetry; incorporate legal counsel determinations (Section 11); enable `new_users` -> `enforce_all` rollout with grace-period notifications. | Phase 2D + Legal Review | Full test suite + release readiness verification + legal sign-off complete. |

---

## 11. Legal-Review Questions (India DPDP Act & Rules)

In India, processing children's personal data is governed primarily by the **Digital Personal Data Protection Act, 2023 (DPDP Act)** (notably **Section 2(f)**, **Section 5** Notice, **Section 6** Consent & Withdrawal, **Section 8** General Obligations including Security Safeguards & Breach Notification, **Section 9** Processing of Personal Data of Children, and **Section 12** Right to Correction and Erasure) together with the notified **DPDP Rules**.

**Technical controls alone do not establish legal compliance.** The following determinations **must be confirmed by qualified legal counsel** prior to production enforcement:

1. **Applicable Age Threshold & Educational Exemptions:**
   - Under Section 2(f) of the DPDP Act, a "child" is an individual under 18 years of age; however, Section 9(5) empowers the Central Government to notify exemptions or lowered age thresholds for specific classes of Data Fiduciaries or purposes (e.g., certain educational or child-safety contexts).
   - *Legal Question:* Should DyslexAid treat **all** student accounts as minors requiring parental consent by default, apply a strict `< 18` age gate (with date-of-birth/age declaration), or does any notified educational institution exemption apply? Do **not** hard-code an unreviewed age cutoff as legally sufficient.
2. **Sufficiency of Verifiable Parental Consent (VPC) Mechanism:**
   - Section 9(1) requires obtaining *verifiable consent* of the parent or lawful guardian in the manner prescribed by the DPDP Rules (such as reliable identity/age verification via government-backed digital identity/DigiLocker tokens or existing verified parent details).
   - *Legal Question:* For DyslexAid's user base (including Indian government and private primary schools), is email-verification + OTP + signed guardian declaration legally sufficient, or are DigiLocker/Virtual Token/Aadhaar-eKYC or school-verified guardian attestations mandatory?
3. **School-Mediated vs. Direct Parent Consent:**
   - *Legal Question:* When a teacher onboards a classroom, can a school/educator act as an authorized intermediary to invite or attest parents, or must DyslexAid collect direct verifiable consent from each parent/guardian before classroom onboarding and screening?
4. **Prohibition on Tracking, Behavioral Monitoring & Targeted Advertising (Section 9(3)):**
   - Section 9(3) prohibits tracking or behavioral monitoring of children or targeted advertising directed at children, and Section 9(2) prohibits processing likely to cause detrimental effect on a child's well-being.
   - *Legal Question:* Confirm that DyslexAid's adaptive learning telemetry (`activity_attempts`, `reading_sessions`, `speech_reading_analyses`, `gamification_summaries`) qualifies strictly as core educational service delivery rather than prohibited "behavioral monitoring", and confirm that zero third-party analytics/ad SDKs exist.
5. **Cross-Border & Third-Party AI Processing (Gemini / Anthropic Claude):**
   - Student responses, reading excerpts, and profile attributes are transmitted to external LLM APIs (`generativelanguage.googleapis.com`, `api.anthropic.com`).
   - *Legal Question:* What specific disclosures in the Section 5 Notice (countries/jurisdictions of data processors, zero-training/API data retention terms, sub-processor agreements) are required, and must AI processing be a separate opt-in purpose (`thirdPartyAiTutorAndGemini`)?
6. **Non-Clinical Framing & Health/Disability Data Classification:**
   - DyslexAid stores dyslexia screening scores (`screening_results`, `readingProfile`) and speech fluency metrics.
   - *Legal Question:* Confirm whether any regulatory requirements beyond DPDP (such as clinical/medical device boundaries or Indian disability/education privacy guidelines) apply to storing screening indicators and sharing them with teachers/parents.
7. **Consent Audit Log Retention vs. Right to Erasure (Section 12 & Section 8(7)):**
   - *Legal Question:* When a student or parent exercises account deletion (`POST /api/auth/delete-account`), for how long must DyslexAid retain pseudonymized/de-identified `consent_audit_logs` to prove historical consent/withdrawal compliance without violating erasure obligations?
8. **Grievance Redressal & Data Protection Officer (DPO) Details:**
   - *Legal Question:* Confirm the designated Grievance Officer contact details, response SLA, and localized Notice text (English + regional languages like Hindi, Marathi, Tamil) required under Section 5 and Section 13 of the DPDP Act.
