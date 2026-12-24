# DyslexAid V2 — Phase 2A.1 Security Verification, Hardening & Safe Git Integration

**Date:** December 24, 2026  
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`  
**Branch:** `main` (tracking `origin/main`)  
**Base Commit:** `52800d6` (`fix(ci): remove conflicting npm workspace declaration`)  
**Scope:** Security verification, targeted defect remediation, regression testing, untracked documentation/media review, and safe Git checkpointing of Phase 2A work. **Phase 7 and DPDP Phases 2B–2E were not started.**

---

## 1. Scope

This maintenance phase verified the existing uncommitted Phase 2A security changes and remediated three confirmed defects without expanding feature scope:

1. **SSE ticket MongoDB TTL index & date storage:** Converted `sse_tickets.expiresAt` from integer epoch seconds to timezone-aware UTC `datetime` (required for MongoDB TTL expiration) and added an idempotent TTL index migration helper (`_ensure_ttl_index`) while preserving backward-compatible application-level expiry validation.
2. **Invitation claim recovery:** Added conditional compensating rollback (`_release_claimed_invitation`) so `DuplicateKeyError` or transient DB errors during `parent_links.insert_one` restore the invitation to `active` instead of leaving it burned; also checked all existing link states on `(parentId, studentId)` before claiming.
3. **Speech analysis parameter cleanup:** Removed the unused `is_teacher` parameter from the internal `get_speech_analysis_for_session` helper and updated its caller in `backend/routers/v2_reading.py`.

Out of scope for Phase 2A.1: DPDP Phases 2B–2E parental consent implementation, frontend Delete Account UI, Phase 7 work, new product features, and production deployment.

---

## 2. Initial Working-Tree State

- **Confirmed root:** `C:\Users\Munis Shikalgar\OneDrive\Desktop\projects\dyslexia 2.0\Dyslexia`
- **Branch / Upstream:** `main...origin/main` (HEAD at `52800d6`, synchronized with `origin/main`)
- **Key historical commits verified:**
  - `52800d6` — `fix(ci): remove conflicting npm workspace declaration` (`1` file, `-3` lines)
  - `0de9f87` — `docs(audit): add comprehensive V2 feature gap audit report and roadmap` (`1` file, `+292` lines)
  - `263e4b4` — `feat(auth): implement secure recoverable account deletion and jwt invalidation` (`5` files, `+751 / -10`)
  - `73ae5c0` — `feat(auth): implement production-ready authentication, password recovery, and email verification` (`14` files, `+1983 / -67`)
  - `b23926c` — `fix(ui): improve cross-app consistency and accessibility` (`50` files, `+655 / -365`)
- **Modified tracked files at start (`21` files, `+405 / -184`):**
  - Backend: `core/logging_config.py`, `database/database.py`, `deps/deps.py`, `routers/chat.py`, `routers/dyslexia_test.py`, `routers/notifications.py`, `routers/scan.py`, `routers/screening.py`, `routers/simplify.py`, `routers/v2_parent.py`, `routers/v2_reading.py`, `routers/v2_tutor.py`, `services/account_deletion_service.py`, `services/ai_service.py`, `services/learning/speech_analysis.py`, `services/parent/parent_service.py`
  - Tests: `test_phase11_parent_portal.py`, `test_phase19_release_validation.py`, `test_phase6_ai_tutor.py`
  - Frontend: `frontend/src/api/client.js`, `frontend/src/context/NotifContext.jsx`
- **Untracked files at start:**
  - `backend/test_phase2a_security_idor.py`
  - `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md`
  - `docs/VIDEO_DEMO_FEATURE_AUDIT.md`
  - `docs/DYSLEXAID_SCREENSHOT_CHECKLIST.md`
  - `docs/DYSLEXAID_VIDEO_RECORDING_GUIDE.md`
  - `project-media-package/` (12 PNG screenshots + 11 markdown docs, ~2.01 MB)
- **Ignored archive confirmed:** `DyslexAid_V2_Project_Media_Package.zip` (~1.90 MB, ignored by `*.zip` in `.gitignore`).
- **Protection rules followed:** No `git reset --hard`, no `git clean`, no force-push, no `git add .` / `git add -A`.

---

## 3. Phase 2A Security Changes Reviewed

All 21 modified files and `test_phase2a_security_idor.py` were inspected directly against the codebase:

- `backend/deps/deps.py`
- `backend/routers/notifications.py`, `backend/database/database.py`, `backend/services/account_deletion_service.py`, `backend/core/logging_config.py`, `frontend/src/api/client.js`, `frontend/src/context/NotifContext.jsx`
- `backend/routers/v2_reading.py`, `backend/services/learning/speech_analysis.py`
- `backend/routers/v2_tutor.py`
- `backend/services/parent/parent_service.py`, `backend/routers/v2_parent.py`
- `backend/routers/chat.py`, `backend/routers/dyslexia_test.py`, `backend/routers/screening.py`, `backend/routers/simplify.py`, `backend/routers/scan.py`, `backend/services/ai_service.py`

*(Note: Actual repository paths are under `backend/deps/`, `backend/routers/`, `backend/services/learning/`, `backend/services/parent/`, and `backend/core/`.)*

---

## 4. Authentication Verification

File: `backend/deps/deps.py`

- **`_resolve_user_and_token_version(authorization)`**: Extracts the Bearer JWT, decodes/validates signature and `exp` via `verify_token_payload`, loads `db.users` excluding `_id` and `passwordHash`, and attaches `_token_version` (defaulting to `1`).
- **`validate_active_user(user, token_version=1)`**:
  - Missing/invalid user → HTTP `401 Unauthorized`.
  - `disabled == True` or `deletionState in ("pending", "deleted")` → HTTP `403 Account disabled`.
  - `db.users.token_version > token_version` → HTTP `401 Session expired. Please sign in again.`
- **`get_current_user`**: Delegates to `_resolve_user_and_token_version` + `validate_active_user`.
- **`get_current_user_optional`**: Returns `None` if user is missing, disabled, in deletion (`pending`/`deleted`), or holds a stale `token_version`. Cannot bypass account-state checks.
- **Role guards**: `require_teacher` and `require_parent` both depend on `get_current_user`.
- **Minor observation (non-blocking):** `authorization.replace("Bearer ", "")` is case-sensitive on the `"Bearer "` prefix (fails closed with `401` if lowercase `"bearer "` is supplied).

---

## 5. SSE Ticket Security Verification

Files: `backend/routers/notifications.py`, `backend/database/database.py`, `backend/services/account_deletion_service.py`, `backend/core/logging_config.py`, `frontend/src/api/client.js`, `frontend/src/context/NotifContext.jsx`

| Control | Status | Details |
|---|---|---|
| Short-lived ticket issuance | **Verified** | `POST /api/notifications/stream-ticket` issues a 60s token (`secrets.token_urlsafe(32)`), rate-limited (`30/60s` per user). |
| Frontend ticket flow | **Verified** | `NotifContext.jsx` calls `notifAPI.createStreamTicket()` then opens `EventSource` with `?ticket=<encoded>`. |
| SHA-256 hashing | **Verified** | Only `ticketHash = sha256(ticket)` is persisted in `db.sse_tickets`; raw ticket is never stored. |
| Query-string JWT rejected | **Verified** | `?token=<jwt>` explicitly raises HTTP `401`. |
| Application-level expiry | **Verified** | `_ticket_expiry_epoch` validates both UTC `datetime` and legacy numeric epoch `expiresAt` values before consumption. |
| Atomic single-use consumption | **Verified** | Conditional `update_one` checks `ticketHash`, `used: False`, and unexpired `expiresAt` (`$or` matching BSON `Date` and legacy `int`), requiring `modified_count == 1`. |
| Concurrent consumption | **Verified** | Tested with `asyncio.gather`: exactly `1` request succeeds and `1` receives HTTP `401`. |
| Mid-stream re-validation | **Verified** | Generator loop re-queries `disabled`, `deletionState`, and `token_version` every 4s and terminates if revoked/disabled. |
| Account deletion cleanup | **Verified** | `db.sse_tickets.delete_many({"userId": ...})` executes in student, parent, teacher, and generic deletion handlers. |
| Log redaction | **Verified** | `RedactingFilter` masks both `ticket=...` query strings and `"ticket": "..."` JSON payloads (unit tested). |

---

## 6. TTL Index Implementation and Verification

### Defect Found
1. In `backend/database/database.py`, `sse_tickets.expiresAt` had a regular ascending index (`expiresAt_1`) without `expireAfterSeconds`.
2. **Critical secondary defect discovered during inspection:** `backend/routers/notifications.py` stored `expiresAt` as an integer epoch timestamp (`int(time.time()) + 60`). MongoDB TTL indexes (`expireAfterSeconds=0`) **only** expire documents whose indexed field is a BSON `Date` (`datetime` UTC). Real local MongoDB inspection confirmed `dyslexaid.sse_tickets` had `47` accumulated documents with integer `expiresAt` values and no `expireAfterSeconds` option.

### Fix Applied
- Added `_ensure_ttl_index(collection, field_name, expire_after_seconds=0)` in `backend/database/database.py`:
  - Inspects `index_information()`.
  - If an existing single-field `[(field_name, 1)]` index already has `expireAfterSeconds == 0`, does nothing (idempotent).
  - If a non-TTL index exists on `[(field_name, 1)]`, drops **only that index** and recreates it with `expireAfterSeconds=0`. Unrelated indexes (`ticketHash_1`, `userId_1`, `_id_`) are untouched.
- Updated `backend/routers/notifications.py` to store `expiresAt` as a timezone-aware UTC `datetime` (`datetime.fromtimestamp(now + SSE_TICKET_TTL_SECONDS, tz=timezone.utc)`).
- Preserved explicit application-level expiry checks and backward compatibility for legacy numeric `expiresAt` documents using type-bracketed `$or` queries.

### Verification Performed
- **Unit tests:** Confirmed missing index creation, non-TTL replacement without dropping unrelated indexes, and idempotency on already-configured TTL indexes.
- **Temporary real MongoDB verification (`dyslexaid_ttl_verify`, dropped after test):**
  - Legacy `expiresAt_1` replaced with `{'key': [('expiresAt', 1)], 'expireAfterSeconds': 0}` while `ticketHash_1` (`unique: True`) and `userId_1` remained intact.
  - Re-running `_ensure_ttl_index` was idempotent.
  - BSON type-bracketing query matched `dt-valid` and `int-valid` while rejecting `dt-exp` and `int-exp`.
  - Atomic `update_one` returned `modified_count == 1` once and `0` on replay.
- **Note:** Existing local `dyslexaid` database was **not** modified directly during this verification. Running backend startup (`init_db`) will automatically upgrade `dyslexaid.sse_tickets`'s `expiresAt_1` index. Historical documents with integer `expiresAt` will not be auto-deleted by MongoDB's TTL monitor and require manual cleanup if desired.

---

## 7. Invitation Recovery Changes

File: `backend/services/parent/parent_service.py`

### Defect Found
- `claim_invitation_code` checked `db.parent_links.find_one({"parentId": parent_id, "studentId": student_id, "status": "active"})`, even though the unique MongoDB index covers `(parentId, studentId)` regardless of `status`.
- If a `DuplicateKeyError` (or unexpected DB error) occurred on `parent_links.insert_one` after claiming the invitation, the invitation remained marked `status: "used"` without creating a link.

### Fix Applied
- Pre-check queries `{"parentId": parent_id, "studentId": student_id}` across all statuses and returns HTTP `409` before claiming if any link already exists (differentiating `"active"` vs other existing link states).
- Added `_release_claimed_invitation(invitation_id, parent_id, claimed_at)`, which conditionally reverts `status: "active"`, `usedAt: None`, and `usedByParentId: None` **only** when `id`, `status: "used"`, `usedByParentId`, and `usedAt` match the exact failing claim.
- Invoked `_release_claimed_invitation` on both `DuplicateKeyError` (re-raising HTTP `409`) and unexpected `Exception` (re-raising).
- Kept atomic conditional claiming (`status: "active"`, `expiresAt >= now`, `modified_count == 1`) unchanged.
- Verified MongoDB transactions are not assumed (standalone local MongoDB does not support multi-document transactions without a replica set).

### Speech Analysis Parameter Cleanup
- Removed unused `is_teacher: bool = False` from `get_speech_analysis_for_session(session_id: str, learner_id: str)` in `backend/services/learning/speech_analysis.py`.
- Updated the sole call site in `backend/routers/v2_reading.py`.
- Preserved mandatory `{"sessionId": session_id, "learnerId": learner_id}` lookup scoping.

---

## 8. Cross-Tenant Authorization Results

| Component | Verified Behavior |
|---|---|
| `v2_reading.py` & `speech_analysis.py` | `_resolve_authorized_learner_id` restricts learners to their own ID (`403` on other `student_id`) and requires teachers to have a non-empty `classroomCode` matching the student's `classroomJoined`. `get_speech_analysis_for_session` always binds `sessionId + learnerId`, preventing cross-student session-ID swapping (`404`). |
| `v2_tutor.py` | `GET /api/v2/tutor/context?learnerId=...` allows self, classroom-verified teacher (`403` if unassigned or wrong classroom), and actively linked parent (`verify_parent_student_access`); denies unlinked/revoked parents and other students (`403`). |
| `parent_service.py` & `v2_parent.py` | `_verify_student_or_classroom_teacher` enforces authorization on both `approve_link_request` and `reject_link_request`. `create_invitation_code` verifies non-empty `classroomCode` and `role: "student"`. Self-link claims return `403`. |

---

## 9. AI Privacy Verification

- **Authentication required** (anonymous calls return `401`): `POST /api/chat`, `POST /api/simplify`, `POST /api/convert-notes`, `POST /api/screening`, `POST /api/dyslexia-test/submit`, `POST /api/scan`.
- **Public endpoints remain accessible** (`200`): `/api/health`, `/api/version`, `/api/dyslexia-test/questions`, `/api/v2/multilingual/languages`.
- **PII minimization:**
  - `backend/routers/chat.py`: Removed student `name` from `_build_personalization` (verified by unit test `test_chat_omits_student_name_pii_from_external_ai_prompt`).
  - `backend/services/ai_service.py`: Replaced student names with `"Learner"` in `generate_lesson_plan`, `generate_ai_plan`, `generate_progress_suggestion`, and omitted `Name` from `chat_reply`.
  - `simplify_with_ai` logs character length (`chars=%d`) instead of raw response body on JSON parse errors.
- **Remaining non-blocking note:** Upstream HTTP error handlers in `backend/services/ai_service.py` (lines 243, 290, 435–436) and `backend/services/learning/tutor_service.py` (line 698) still truncate/log `resp.text` on non-200 HTTP responses from the external provider. This is flagged in Section 17 as a follow-up hardening item.

---

## 10. Tests Executed and Actual Results

| Test Command | Passed | Failed | Skipped | Duration | Environment / DB Mode |
|---|---:|---:|---:|---:|---|
| `python -m pytest test_phase2a_security_idor.py -v --tb=short` (initial run, revealed mock bug in new test) | 18 | 1 | 0 | 3.26s | Mocks (`AtomicMockCollection` / `AsyncMock`) |
| `python verify_real_mongo_ttl.py` (scratch script) | All assertions OK | 0 | 0 | <2s | Real local MongoDB (`dyslexaid_ttl_verify`, dropped after run) |
| `python -m pytest test_phase2a_security_idor.py test_parent_seed.py test_phase11_parent_portal.py test_phase19_release_validation.py test_phase6_ai_tutor.py test_phase5_speech_analysis.py -q --tb=short` | **127** | 0 | 0 | 13.89s | Mocks + FastAPI `TestClient` |
| `python -m pytest backend/ -q --tb=short` (CI env vars: `ENV=test`, `CHAT_OFFLINE_MODE=true`, `DB_NAME=dyslexaid_test`) | **470** | 0 | 0 | 35.74s | Full suite (mostly mocks / FastAPI `TestClient`) |
| `cd frontend && npm run lint` (`eslint --max-warnings 0`) | Exit 0 | 0 | 0 | — | Static ESLint |
| `cd frontend && npm run build` (`vite build`) | Exit 0 | 0 | 0 | 73s | Production Vite bundle (`222` modules) |

*(Note: Running Python `asyncio` inside the Windows command sandbox hung due to loopback socket restrictions needed by `socket.socketpair()`. Backend tests and MongoDB checks were run directly outside the sandbox; frontend lint and build ran inside the sandbox.)*

---

## 11. MongoDB Test Environment Limitations

- **TTL background sweep not waited:** MongoDB's background TTL monitor runs approximately every 60 seconds. Real MongoDB index metadata (`expireAfterSeconds: 0`) and BSON type-bracketing query behavior were verified against `dyslexaid_ttl_verify`, but asynchronous physical document deletion by the TTL thread was not waited out.
- **Standalone MongoDB:** Multi-document transactions require a replica set and are not assumed; invitation recovery uses atomic conditional updates and compensating rollback.
- **Most pytest tests use mocks:** Except for the dedicated temporary MongoDB TTL verification script, the 470-test suite primarily validates logic via mocks and FastAPI `TestClient`.

---

## 12. Production Configuration Gaps

Verified directly from source (`backend/core/config.py`, `backend/services/email_service.py`, `backend/services/ocr_service.py`, `backend/routers/auth.py`, `Dockerfile`, `.env.example`):

1. **Account Deletion UI (missing frontend):** `POST /api/auth/delete-account` is implemented on the backend, but no Delete Account UI exists in `frontend/` (`git grep` returned zero matches).
2. **Email delivery & verification:** `EMAIL_PROVIDER` defaults to `"console"` (records links in memory and logs them) and `REQUIRE_EMAIL_VERIFICATION` defaults to `false`. Production requires real SMTP credentials (`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`) and enabling `REQUIRE_EMAIL_VERIFICATION=true`. Additionally, `POST /api/auth/signup` still issues a JWT when `REQUIRE_EMAIL_VERIFICATION=true` (flagged in the parental consent audit).
3. **AI Provider (Gemini):** `backend/services/ai_service.py` defaults `GEMINI_MODEL` to `"gemini-3.5-flash"` with `REQUEST_TIMEOUT=20`s (`tutor_service.py` uses `TUTOR_TIMEOUT`), whereas `.env.example` lists `GEMINI_MODEL=gemini-2.0-flash`. Live Gemini connectivity was **not** tested in Phase 2A.1 (`CHAT_OFFLINE_MODE=true` was used for deterministic tests).
4. **OCR / Tesseract:** `README.md` documents Tesseract setup for local dev, and `ocr_service.py` handles `TesseractNotFoundError` gracefully by returning `""` (causing `/api/scan` to return HTTP `400`). However, **`Dockerfile` does not install `tesseract-ocr` or `poppler-utils`**, so containerized image OCR and scanned-PDF OCR will fail unless those packages are added to the container image.

---

## 13. DPDP Parental-Consent Limitations

Per `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md`, **verifiable parental consent (Phases 2B–2E) is design-only and NOT implemented**. Outstanding release limitations:

- No `parental_consents` or `consent_audit_logs` collections or `require_consent(purpose)` enforcement dependency exist yet.
- Students can still complete registration, screening, speech analysis, AI tutor chat, and teacher sharing without verified parental consent.
- Existing `parent_links` represent dashboard visibility only and must not be claimed as legal/verifiable DPDP parental consent.
- Students can still approve parent link requests or generate invitation codes; guardianship/adult identity verification is not implemented.

---

## 14. Media and Documentation Review

| Item | Size / Contents | Secret / PII Check | Classification |
|---|---|---|---|
| `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md` | ~61 KB markdown | Clean (no secrets/PII) | **Commit to repository** (security architecture audit) |
| `docs/PHASE_2A_1_SECURITY_VERIFICATION.md` | Markdown report | Clean (no secrets/PII) | **Commit to repository** (Phase 2A.1 record) |
| `docs/VIDEO_DEMO_FEATURE_AUDIT.md` | ~13 KB markdown | Clean (no secrets/PII) | **Keep locally / Requires user decision** (demo/recording doc) |
| `docs/DYSLEXAID_SCREENSHOT_CHECKLIST.md` | ~4.7 KB markdown | Clean (no secrets/PII) | **Keep locally / Requires user decision** (demo/recording doc) |
| `docs/DYSLEXAID_VIDEO_RECORDING_GUIDE.md` | ~11 KB markdown | Clean (no secrets/PII) | **Keep locally / Requires user decision** (demo/recording doc) |
| `project-media-package/` | ~2.01 MB (12 PNGs + 11 docs) | Spot-checked `login.png`, `student-dashboard.png`, `parent-dashboard.png` + grepped text files: fictional demo personas only (*Aarav Sharma*, *Meera Sharma*), no secrets | **Keep locally / Requires user decision** (large binary assets; separate from security commit) |
| `DyslexAid_V2_Project_Media_Package.zip` | ~1.90 MB zip duplicate | Already ignored via `*.zip` in `.gitignore` | **Exclude from repository** (redundant duplicate of `project-media-package/`) |

No files in `project-media-package/` or `DyslexAid_V2_Project_Media_Package.zip` were modified or deleted.

---

## 15. Files Changed in Phase 2A + 2A.1 Commit

- **Phase 2A & 2A.1 security code (21 modified + 1 new test):**
  - `backend/core/logging_config.py`
  - `backend/database/database.py` *(Phase 2A.1: `_ensure_ttl_index` + TTL index on `sse_tickets.expiresAt`)*
  - `backend/deps/deps.py`
  - `backend/routers/chat.py`
  - `backend/routers/dyslexia_test.py`
  - `backend/routers/notifications.py` *(Phase 2A.1: UTC `datetime` `expiresAt` + backward-compatible expiry validation)*
  - `backend/routers/scan.py`
  - `backend/routers/screening.py`
  - `backend/routers/simplify.py`
  - `backend/routers/v2_parent.py`
  - `backend/routers/v2_reading.py` *(Phase 2A.1: removed `is_teacher` arg on `get_speech_analysis_for_session`)*
  - `backend/routers/v2_tutor.py`
  - `backend/services/account_deletion_service.py`
  - `backend/services/ai_service.py`
  - `backend/services/learning/speech_analysis.py` *(Phase 2A.1: removed unused `is_teacher` param)*
  - `backend/services/parent/parent_service.py` *(Phase 2A.1: `_release_claimed_invitation` + full unique-pair pre-check)*
  - `backend/test_phase11_parent_portal.py`
  - `backend/test_phase19_release_validation.py`
  - `backend/test_phase6_ai_tutor.py`
  - `backend/test_phase2a_security_idor.py` *(Phase 2A.1: added 7 new tests covering TTL index, concurrent SSE ticket use, UTC expiry, account deletion cleanup, log redaction, invite recovery, and speech service binding)*
  - `frontend/src/api/client.js`
  - `frontend/src/context/NotifContext.jsx`
- **Security documentation:**
  - `docs/PARENTAL_CONSENT_ARCHITECTURE_AUDIT.md`
  - `docs/PHASE_2A_1_SECURITY_VERIFICATION.md`

---

## 16. Git Commit and Push Details

- Recorded in final report after executing the commit and push on `main` → `origin/main` (this file is committed together with the verified Phase 2A/2A.1 changes).

---

## 17. Remaining Security Risks

1. **No verifiable DPDP parental consent enforcement (Critical for child-facing production):** Phases 2B–2E remain unimplemented.
2. **Legacy integer `expiresAt` records in existing `dyslexaid.sse_tickets`:** Existing `47` documents from before Phase 2A.1 will not be purged by MongoDB's TTL monitor unless deleted manually (they are still rejected by application expiry checks).
3. **External AI HTTP error body truncation in logs:** `ai_service.py` and `tutor_service.py` still log truncated `resp.text` on non-200 HTTP errors, and `chat.py` / `tutor_service.py` send `displayName` or clinical-style profile fields (though `chat.py` no longer sends `name`). Consolidating all AI calls behind a single consent-gated PII-stripping gateway is planned for DPDP Phases 2B–2E.
4. **Signup issues JWT even when `REQUIRE_EMAIL_VERIFICATION=true`:** To be tightened alongside authentication/consent enforcement.
5. **No frontend Delete Account flow** and **no `tesseract-ocr`/`poppler-utils` in `Dockerfile`**.
6. **Case-sensitive `"Bearer "` stripping** in `backend/deps/deps.py`.
