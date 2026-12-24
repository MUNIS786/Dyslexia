# DyslexAid V2 — Phase 2B: DPDP Parental Consent Data Model & Backend Foundation

**Date:** December 24, 2026  
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`  
**Branch:** `main` (base commit `40c33dc`)  
**Status:** Foundation Implemented & Tested (**Consent Enforcement NOT Enabled — `V2_PARENTAL_CONSENT_MODE="off"`**)

> **Compliance Disclaimer:** Implementing a consent data model, database indexes, and backend service foundation does **not** establish legal compliance with India's Digital Personal Data Protection Act, 2023 (DPDP Act) or DPDP Rules. Legal counsel sign-off (Section 11 of `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md`), API/guard enforcement (Phase 2C), frontend UX (Phase 2D), and migration/rollout (Phase 2E) remain required.

---

## 1. Architecture Audit Findings & Refinements

Baseline verified before Phase 2B edits:
- Branch `main...origin/main` at `40c33dc` (`781263b` Phase 2A/2A.1 security hardening + `40c33dc` audit/verification docs).
- Existing `parent_links`, `parent_invitations`, and `parent_requests` collections represent **dashboard visibility/linking only**, not legal or verifiable parental consent.
- Existing `account_deletion_service.py` cleans up 26+ student collections and isolates parent deletion from child data. No `parental_consents` or `consent_audit_logs` collections existed prior to Phase 2B.

### Refinements Made vs. Initial Architecture Sketch
1. **One document per `(studentId, parentId, purpose)` version** (instead of a single nested `processingPurposes` map per student-parent pair): Makes purpose-specific lookups, partial-unique duplicate prevention, versioning (`recordVersion` + `previousConsentId`), and immutable per-purpose withdrawal history exact at the MongoDB index layer.
2. **Explicit 5-state foundation lifecycle:** `pending`, `granted`, `denied`, `withdrawn`, `expired`. Verification progress is tracked orthogonally via `verificationStatus`, `verificationLevel`, `verificationMethod`, and `legalGuardianVerified`, avoiding premature state explosion before Phase 2C/2D OTP/verification routes exist.
3. **Retention of consent & audit records:** No TTL index (`expireAfterSeconds`) is applied to `parental_consents` or `consent_audit_logs` so historical proof is never auto-deleted silently. Retention periods remain pending legal counsel review.

---

## 2. Implemented Consent Schema (`backend/models/v2_consent.py`)

### Key Fields on `ConsentRecord` (`db.parental_consents`)
- **Identifiers:** `consentId` (UUID v4), `studentId`, `parentId`, `relationship` (`mother | father | legal_guardian | parent`)
- **Scope & State:** `purpose` (controlled `ConsentPurpose`), `status` (`pending | granted | denied | withdrawn | expired`)
- **Versioning:** `consentVersion` (`"2026.1"`), `policyVersion` (`"2026.1"`), `recordVersion` (monotonic int per `(studentId, parentId, purpose)`), `previousConsentId`
- **Verification Metadata:** `verificationStatus` (`unverified | verified | failed`), `verificationLevel` (`unverified | email_verified | id_verified | school_attested`), `verificationMethod` (`none | email_otp | signed_declaration_plus_email | digilocker_id_token | school_verified_guardian | admin_override`), `legalGuardianVerified` (bool — defaults `False`, never implied by `parent_links`), `evidenceRef` (`ConsentEvidenceRef` — opaque `provider`, `tokenHash`, `attestationRef`, `verifiedAt`; never raw OTPs or government IDs)
- **Collection Metadata:** `collectionMethod`, `source`, `declarationAccepted`, `declarationTextHash`, `noticeLanguage`
- **Actor & Server-Controlled Timestamps:** `requestedByUserId`, `requestedByRole`, `requestedAt`, `consentedAt`, `deniedAt`, `withdrawnAt`, `withdrawnByUserId`, `decisionReason`, `expiresAt`, `createdAt`, `updatedAt`

### State Transition Rules (`ALLOWED_CONSENT_TRANSITIONS`)
- `pending` → `granted | denied | withdrawn | expired`
- `granted` → `withdrawn | expired`
- `denied`, `withdrawn`, `expired` → **terminal / immutable** (re-consent creates a new versioned record linking `previousConsentId`).

### Mass-Assignment Protection
- `ConsentRequestCreate` and `ConsentDecisionInput` use `ConfigDict(extra="forbid")`, blocking injected fields such as `status`, `legalGuardianVerified`, `verificationLevel`, `consentedAt`, or `consentId`.
- `ConsentPublicView` strips `evidenceRef.tokenHash` before returning records to callers.

---

## 3. Collection and Index Design (`backend/database/database.py`)

Implemented via idempotent, non-destructive `init_consent_indexes(target_db=None)` invoked from `init_db()`:

- **`db.parental_consents`**
  - `uniq_consent_id`: `consentId` (`unique=True`)
  - `idx_student_purpose_status`: `(studentId, purpose, status)`
  - `idx_parent_student_status`: `(parentId, studentId, status)`
  - `idx_student_created_desc`: `(studentId, createdAt: -1)`
  - `idx_parent_created_desc`: `(parentId, createdAt: -1)`
  - `idx_consent_expires_at`: `(expiresAt)` *(non-TTL)*
  - `uniq_active_student_parent_purpose`: `(studentId, parentId, purpose)` (`unique=True`, `partialFilterExpression={"status": {"$in": ["pending", "granted"]}}`) — guarantees at most one active (`pending`/`granted`) record per tuple while permitting unlimited historical terminal records.
- **`db.consent_audit_logs`**
  - `uniq_consent_event_id`: `eventId` (`unique=True`)
  - `idx_audit_consent_ts_desc`: `(consentId, timestamp: -1)`
  - `idx_audit_student_ts_desc`: `(studentId, timestamp: -1)`
  - `idx_audit_parent_ts_desc`: `(parentId, timestamp: -1)`
  - `idx_audit_purpose_event_ts_desc`: `(purpose, eventType, timestamp: -1)`

If an index conflicts with pre-existing data, `init_consent_indexes` logs and **re-raises** rather than silently deleting records. No existing collections or `parent_links` are modified or dropped.

---

## 4. Controlled Purpose Registry

Derived directly from `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md` (Section 6.2):

| Purpose ID | Data / Processing Activity | External Transfer | Consent Required | Request Roles | Grant / Withdraw Roles | Planned Behavior When Missing / Withdrawn (Phase 2C) |
|---|---|---|---|---|---|---|
| `coreLearningAccount` | Learner profile metadata, personal library, transient OCR scan uploads | No | Yes | `student`, `parent`, `teacher` | `parent` | Restrict personal scan & core account processing; offer export/erasure on withdrawal |
| `dyslexiaScreeningAndProfiling` | `screening_results`, `prediction_history`, `users.readingProfile` | No | Yes | `student`, `parent`, `teacher` | `parent` | Block screening submissions & profile computation (`403`) |
| `adaptiveLearningAndProgress` | `learner_profiles`, `learning_states`, `activity_attempts`, `adaptive_recommendations`, `progress`, `daily_tasks`, gamification | No | Yes | `student`, `parent`, `teacher` | `parent` | Block adaptive recalibration, progress updates & insights |
| `speechAndReadingAnalysis` | `reading_sessions`, `speech_reading_analyses` (derived metrics only; no raw audio) | No | Yes | `student`, `parent`, `teacher` | `parent` | Block reading session & speech alignment persistence |
| `thirdPartyAiTutorAndGemini` | `tutor_conversations` & minimized educational prompts sent to Gemini / Claude / gateway | **Yes** | Yes | `student`, `parent`, `teacher` | `parent` | Block external LLM egress; allow deterministic offline fallback only if core consent permits |
| `teacherClassroomSharing` | Classroom roster visibility, submissions, interventions, teacher analytics rollups | No | Yes | `student`, `parent`, `teacher` | `parent` | Exclude learner detail access from teacher analytics views |

---

## 5. Service Operations Implemented (`backend/services/consent/`)

- `create_pending_consent_request(actor_user, payload)` — Validates schema, purpose, roles, distinct student/parent IDs & emails, enrolled classroom for teachers, active link for parents, duplicate prevention (`409`), monotonically incremented `recordVersion`, and emits `CONSENT_REQUEST_CREATED`.
- `get_student_consent_records(actor_user, student_id, purpose=None, include_history=True)` — Authorized for self student, actively linked parent (scoped strictly to their own `parentId`), or enrolled classroom teacher. Lazily expires stale records. Returns `ConsentPublicView`.
- `get_parent_consent_history(actor_user, student_id=None, purpose=None)` — Strictly `parent` role, scoped to `parentId == actor.id`.
- `validate_consent_ownership(actor_user, consent_id, require_parent_owner=False)` — Enforces record ownership and rejects cross-student/cross-parent/cross-classroom access (`403`).
- `is_consent_active_and_valid(student_id, purpose, parent_id=None, min_consent_version=None)` — Checks active unexpired `granted` consent and version match; lazily expires overdue records. Always reports accurate `legalGuardianVerified`.
- `record_consent_decision(actor_user, consent_id, decision_input)` — Strictly owning parent only; enforces `ALLOWED_CONSENT_TRANSITIONS`, requires `declarationAccepted=True` and active `parent_links` for `granted`, uses atomic conditional `update_one`, sets server timestamps, clears pending `expiresAt` upon grant, and emits `CONSENT_GRANTED` / `CONSENT_DENIED` / `CONSENT_WITHDRAWN`.
- `mark_consent_record_verified(actor_user, consent_id, ...)` — Controlled internal verification hook; blocks **both** students and parents from self-verifying; allows teachers **only** `school_attested` for classroom learners; allows trusted `system` callbacks for `email_verified` / `id_verified` / `school_attested`. Emits `CONSENT_RECORD_VERIFIED` without auto-granting consent.

*(No HTTP routes or blocking middleware were added in Phase 2B. Feature flag `V2_PARENTAL_CONSENT_MODE` in `backend/core/config.py` defaults to `"off"`.)*

---

## 6. Authorization & Security Protections

- Rejects unauthenticated (`401`), disabled (`403`), and deletion-pending/deleted (`403`) actors.
- Prevents self-consent (`studentId == parentId` or matching emails → `403`).
- Prevents cross-student, cross-parent, and cross-classroom access (`403`).
- Prevents students, unrelated parents, and teachers from granting, denying, or withdrawing consent (`403`).
- Prevents mass assignment (`extra="forbid"`) and arbitrary status overrides.
- Prevents logging of raw emails, names, OTPs, tokens, or `evidenceRef.tokenHash`.
- Uses atomic conditional updates for expiry, duplicate prevention, and decision transitions.
- Does **not** modify `parent_links` semantics or weaken existing Phase 2A/2A.1 protections.

---

## 7. Audit Event Model (`backend/services/consent/consent_audit.py`)

Append-only `db.consent_audit_logs` records events:
- `CONSENT_REQUEST_CREATED`
- `CONSENT_GRANTED`
- `CONSENT_DENIED`
- `CONSENT_WITHDRAWN`
- `CONSENT_EXPIRED`
- `CONSENT_RECORD_VERIFIED`

Each event stores `eventId`, `consentId`, `studentId`, `parentId`, `purpose`, `eventType`, `actorUserId`, `actorRole`, `previousStatus`, `newStatus`, `consentVersion`, `policyVersion`, `verificationLevel`, `verificationMethod`, `note`, and server-controlled UTC `timestamp`. No update or delete helpers are exposed.

---

## 8. Test Coverage & Verification Results

- **New unit suite:** `backend/test_phase2b_consent_foundation.py` (`9` test methods covering purpose registry, idempotent index creation, conflict propagation, parent-link separation, pending/grant/withdraw/v2 history preservation, denied/expired handling, cross-tenant/role/disabled authorization, mass assignment/invalid purpose/invalid transition rejection, audit PII safety, and anti-self-verification guard).
- **Isolated real MongoDB check (`dyslexaid_consent_verify`, dropped after test):**
  - All 7 `parental_consents` indexes and 5 `consent_audit_logs` indexes created and confirmed idempotent.
  - Zero TTL (`expireAfterSeconds`) options on consent/audit collections.
  - Partial unique index blocked duplicate `pending` and `granted` records with `DuplicateKeyError`, permitted distinct purposes, and permitted multiple terminal historical records (`withdrawn`, `denied`, `expired`) + new active `granted` record (`total=4`).
- **Targeted regression command:** `python -m pytest test_phase2b_consent_foundation.py test_phase2a_security_idor.py test_parent_seed.py test_phase11_parent_portal.py -q --tb=short` → **55 passed in 14.77s**.
- **Full backend test suite:** `python -m pytest backend/ -q --tb=short` (CI env vars: `ENV=test`, `CHAT_OFFLINE_MODE=true`, `DB_NAME=dyslexaid_test`) → **479 passed, 0 failed, 0 skipped in 38.05s**.

---

## 9. Known Limitations & Remaining Work

### Phase 2B Limitations (Intentional)
- **No enforcement active:** `V2_PARENTAL_CONSENT_MODE` defaults to `"off"`; existing application features behave identically until Phase 2C.
- **No `/api/v2/consent/*` HTTP routes yet:** Belongs to Phase 2C.
- **No legal guardian / OTP / DigiLocker verification workflow yet:** `legalGuardianVerified` remains `False` unless set by a trusted verification callback.
- **Account deletion hooks for `parental_consents` / `consent_audit_logs` not yet wired:** Pending retention-vs-erasure legal confirmation and Phase 2C integration.
- **No frontend consent UI:** Belongs to Phase 2D.

### Roadmap (Not Started)
- **Phase 2C:** `/api/v2/consent/*` REST router, `require_consent(purpose)` FastAPI guard, unified AI egress wrapper (`ai_service.py`, `chat.py`, `tutor_service.py`), account-deletion hooks, and `RedactingFilter` expansion.
- **Phase 2D:** Frontend Consent Notice, Guardian Verification, Purpose Toggles, Withdrawal UX, Student Pending Consent Gate, and Delete Account UI.
- **Phase 2E:** Legal counsel review sign-off (DPDP Section 11 questions), demo consent seeding, `audit` → `new_users` → `enforce_all` phased rollout.
