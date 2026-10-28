# DyslexAid V2 — Comprehensive Feature Gap Audit

**Author:** Senior Software Architect & Lead QA Engineer<br>
**Date:** October 2026<br>
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`<br>
**Baseline Commit:** `73ae5c0` (`feat(auth): implement production-ready authentication, password recovery, and email verification`)<br>
**Audit Scope:** Full-stack inspection of Frontend (`React 18`, `Vite`, `Tailwind CSS`), Backend (`FastAPI`, `Python 3.10+`), Database (`MongoDB`), AI Services, and Test Suites (`pytest`, 441 automated tests).

---

## 1. Executive Summary & Audit Methodology

### 1.1 Objective & Approach
This audit provides a rigorous, code-grounded architectural and quality assurance evaluation of **DyslexAid V2** prior to the implementation of any new features. Every feature requirement was traced from the database models and backend services through API endpoints, frontend routing, and interactive UI components to automated test cases.

Features were categorized strictly according to verifiable criteria:
- **Complete:** Implemented end-to-end across database, API routes, services, frontend UI, and backed by automated test coverage.
- **Partially Implemented:** Functional components exist in frontend or backend, but specific sub-capabilities, workflows, or integrations are missing or disconnected.
- **Missing:** Requirement is not implemented in either frontend or backend (e.g., placeholder only or entirely absent).
- **Broken:** Implementation exists but produces unhandled runtime exceptions, broken state, or schema mismatches.
- **Not Verifiable:** Functionality cannot be verified without external third-party production credentials (e.g., real Twilio/SMTP or cloud-only APIs).

### 1.2 High-Level Summary by Requirement

| # | Requirement Area | Status | End-to-End Summary |
|---|------------------|--------|---------------------|
| **1** | **Smart Reading Coach** | **Partially Implemented** | Real-time speech analysis, syllable badges, audio replay, guided word highlighting work end-to-end. Standalone difficult-word drill/flashcard practice is missing. |
| **2** | **Progress Dashboard** | **Complete** | Historical records, weekly/monthly trends, reading accuracy (WPM, error rate), phoneme breakdown, and student-friendly non-clinical reports work end-to-end. |
| **3** | **Teacher Portal** | **Partially Implemented** | Class management, student rosters, assignments, due dates, OCR passage uploads, and drill-downs work. Downloadable reports (CSV/PDF export) are completely missing. |
| **4** | **Parent Dashboard** | **Complete** | Secure single-use invitation code linking, request/approval flow, access revocation, student progress summaries, home activity recommendations, and RBAC isolation work end-to-end. |
| **5** | **Gamification** | **Partially Implemented** | Point economy, ledger auditing, badges, streaks, and milestone progression are fully implemented and tested. Playable educational mini-games (e.g., Sound Match) are missing. |
| **6** | **Accessibility** | **Complete** | OpenDyslexic/Lexend fonts, custom letter/line/word spacing, high contrast, visual color tint overlay, reading ruler, and TTS speed controls work across the application. |
| **7** | **Offline Mode** | **Missing / Incomplete** | Backend has heuristic offline fallbacks for AI tutor and text simplifier. PWA Service Worker caching, local IndexedDB session queue, and safe sync are missing. |
| **8** | **Multilingual Learning** | **Partially Implemented** | Multilingual UI (English, Hindi, Marathi), Devanagari syllabification, and Level 1–2 passages exist. Advanced Marathi/Hindi reading passages and cross-lingual pronunciation evaluation are missing. |
| **9** | **AI Tutor** | **Partially Implemented** | Socratic explanations, contextual grounding, phonemic hints, safety guardrails, and offline rule-based fallbacks work. Speech-to-text (voice input) on Tutor conversation screen is missing. |
| **10** | **Production & Child-Data Safety** | **Partially Implemented** | Strict role-based JWT auth, sliding-window rate limiting, and zero-raw-audio persistence are implemented. Explicit COPPA parent consent records, student account deletion (GDPR erasure), and automated retention policies are missing. |

---

## 2. Comprehensive 10-Requirement Feature Gap Matrix

| Req # | Requirement Name | Sub-Capabilities Checked | Status | Key Frontend Components | Backend Routers & Services | DB Collections | Automated Pytest Tests | Missing / Incomplete Functionality |
|:---:|:---|:---|:---:|:---|:---|:---|:---|:---|
| **1** | **Smart Reading Coach** | • Word highlighting<br>• Syllable breakdown<br>• Pronunciation replay<br>• Difficult-word practice | **Partially Implemented** | `ReadingPassage.jsx`<br>`DifficultWords.jsx`<br>`ReadingCoach.jsx`<br>`useReadingCoach.js` | `routers/v2_reading.py`<br>`services/learning/reading_service.py`<br>`services/learning/speech_analysis.py` | `reading_passages`<br>`reading_sessions`<br>`learner_profiles` | `test_phase3_reading_coach.py` (28 tests)<br>`test_reading_coach_api.py` | Standalone difficult-word practice / flashcard drill mode is absent. Difficult words are recorded during session but not reviewable outside passage reading. |
| **2** | **Progress Dashboard** | • Historical records<br>• Weekly/monthly trends<br>• Reading accuracy & fluency (WPM)<br>• Student-friendly reports | **Complete** | `ProgressPage.jsx`<br>`LearningInsightsPage.jsx`<br>`components/insights/*` | `routers/progress.py`<br>`routers/v2_learning_insights.py`<br>`services/learning/learning_insights_service.py` | `reading_sessions`<br>`activity_attempts`<br>`learner_profiles` | `test_phase6_learning_insights.py` (37 tests)<br>`test_progress.py` | None. Full aggregation, historical time windows (7d, 30d, 90d), charts, and non-clinical encouraging summaries are complete. |
| **3** | **Teacher Portal** | • Class management<br>• Assignments & due dates<br>• Student progress drill-down<br>• Downloadable reports | **Partially Implemented** | `ClassroomDetailPage.jsx`<br>`AssignmentsPage.jsx`<br>`StudentDetailPage.jsx`<br>`TeacherDashboardPage.jsx` | `routers/teacher.py`<br>`routers/assignments.py`<br>`routers/classroom.py`<br>`routers/v2_teacher_analytics.py` | `classrooms`<br>`assignments`<br>`assignment_submissions`<br>`users` | `test_phase7_teacher_analytics.py` (31 tests)<br>`test_teacher.py` | **Downloadable reports (CSV/PDF export) are completely missing.** No export endpoint in `v2_teacher_analytics.py` or download button in frontend. |
| **4** | **Parent Dashboard** | • Secure child linking<br>• Progress summaries<br>• Home activities<br>• Correct access permissions | **Complete** | `ParentDashboard.jsx`<br>`LinkChildModal.jsx`<br>`ChildProgressSummary.jsx`<br>`HomeActivitiesCard.jsx` | `routers/v2_parent.py`<br>`services/parent/parent_service.py` | `parent_child_links`<br>`parent_link_codes`<br>`parent_activity_feedback` | `test_phase10_parent_portal.py` (42 tests) | None. Single-use invitation code (48h expiry), approval/rejection, link revocation, and non-clinical home activities are tested end-to-end. |
| **5** | **Gamification** | • Points economy<br>• Badges catalog & unlock<br>• Daily streaks<br>• Milestones<br>• Educational games | **Partially Implemented** | `RewardsPage.jsx`<br>`BadgeCard.jsx`<br>`RewardHistoryList.jsx`<br>`MilestoneProgressBar.jsx` | `routers/v2_gamification.py`<br>`services/learning/gamification_service.py` | `gamification_profiles`<br>`reward_events`<br>`badge_definitions` | `test_phase9_gamification.py` (39 tests) | **Playable educational games are missing.** Badge and milestone lists refer to game concepts ("Sound Match", "Word Hunt"), but no playable game interface or engine exists. |
| **6** | **Accessibility** | • Adjustable fonts (OpenDyslexic)<br>• Letter/line/word spacing<br>• Contrast & visual tints<br>• Focus mode / Reading ruler<br>• Text-to-speech & playback speed | **Complete** | `AccessibilityContext.jsx`<br>`ReadingRuler.jsx`<br>`VisualTintOverlay.jsx`<br>`useTTS.js`<br>`AccessibilityControls.jsx` | `routers/v2_accessibility.py`<br>`services/accessibility/accessibility_service.py` | `accessibility_profiles` | `test_phase5_accessibility.py` (34 tests) | None. Persisted accessibility profiles, full UI integration, keyboard focus trap, WCAG 2.1 AA compliant contrast modes, and custom color overlays are fully functional. |
| **7** | **Offline Mode** | • Cached lessons<br>• Offline practice<br>• Persistent local progress<br>• Safe synchronization | **Missing / Incomplete** | No Service Worker registered in `index.html` or `main.jsx`. No IndexedDB cache. | `services/offline_simplifier.py`<br>`services/learning/tutor_service.py` (fallback only) | N/A | None for frontend offline caching or sync queues. | **Critical Gap:** Frontend has no PWA service worker, no local storage lesson caching, and no background sync queue for offline reading attempts. Backend only provides heuristic fallbacks. |
| **8** | **Multilingual Learning** | • Supported languages (EN, HI, MR)<br>• Language-specific content<br>• Multilingual pronunciation<br>• Reading evaluation | **Partially Implemented** | `LanguageSelector.jsx`<br>`i18n/` dictionaries (`en.json`, `hi.json`, `mr.json`) | `routers/v2_multilingual.py`<br>`services/learning/reading_service.py`<br>`services/learning/speech_analysis.py` | `reading_passages`<br>`multilingual_content` | `test_phase4_multilingual.py` (26 tests) | UI localization and basic Devanagari phoneme split are complete. Intermediate/advanced reading passages in Hindi and Marathi are missing; speech alignment on Indian languages is rudimentary. |
| **9** | **AI Tutor** | • Context-aware explanations<br>• Adaptive exercises<br>• Speech input (STT)<br>• Safe fallback & grounding | **Partially Implemented** | `TutorPage.jsx`<br>`TutorChat.jsx`<br>`TutorPromptSuggestions.jsx` | `routers/v2_tutor.py`<br>`services/learning/tutor_service.py`<br>`services/learning/tutor_context.py` | `tutor_conversations`<br>`learner_profiles` | `test_phase2_personal_ai_tutor.py` (33 tests) | Contextual grounding and heuristic offline fallbacks are complete. **Speech input (STT voice dictation) is missing from Tutor chat UI** (present only in Reading Coach). |
| **10** | **Production & Child-Data Safety** | • Role permissions (RBAC)<br>• Parent consent<br>• Account deletion (GDPR)<br>• Retention policies<br>• Audit logs & rate limiting | **Partially Implemented** | `AuthPages.jsx`<br>`ProtectedRoute.jsx` | `deps/deps.py`<br>`routers/auth.py`<br>`services/auth_rate_limiter.py`<br>`database.py` | `users`<br>`audit_logs`<br>`parent_child_links` | `test_auth_flow.py` (22 tests)<br>`test_rbac.py` | **Child privacy compliance gaps:** No parental consent verification flow prior to child registration; no self-service or parent-mediated "Right to Erasure" account deletion endpoint; no automated data retention pruning cron. |

---

## 3. Deep-Dive Gap Analysis by Requirement

### 3.1 Requirement 1: Smart Reading Coach
- **Existing Implementation:**
  - `frontend/src/features/reading/ReadingPassage.jsx` supports interactive word highlighting, paragraph tap navigation, sentence guide, and TTS speech synchronization via `window.speechSynthesis`.
  - `backend/services/learning/speech_analysis.py` performs Levenshtein-distance word alignment, phoneme diff identification, WPM calculation, and hesitation penalty calculations.
  - Syllable breakdown is calculated in `services/learning/reading_service.py` (`syllabify_word` with hyphen and bullet rendering) and displayed in `frontend/src/features/reading/DifficultWords.jsx`.
- **Identified Gaps:**
  - **No Standalone Practice Mode:** While difficult words encountered during a passage reading session are detected and saved in `reading_sessions.difficult_words`, there is no dedicated "Difficult Words Practice Deck" or review mode where students can revisit their accumulated list of stumbling words across sessions.
  - **Pronunciation Audio Replay is Client-Only:** Audio replay uses browser TTS (`window.speechSynthesis`), which sounds unnatural and varies drastically across student devices/browsers (especially for Devanagari text). No pre-recorded or high-quality synthesized audio endpoint exists on the backend.

### 3.2 Requirement 2: Progress Dashboard
- **Existing Implementation:**
  - End-to-end integration between `frontend/src/pages/student/ProgressPage.jsx`, `LearningInsightsPage.jsx`, and backend `routers/v2_learning_insights.py`.
  - Calculates accuracy percentages, fluency (words per minute), consistency index, phonemic challenge categories, and 7d/30d/90d historical trends.
  - Generates student-friendly, non-clinical summaries (e.g., "Word Explorer", "Consistent Reader") without stigmatizing medical terms.
- **Identified Gaps:**
  - None. This requirement is **Complete** and verified with 37 unit and integration tests.

### 3.3 Requirement 3: Teacher Portal
- **Existing Implementation:**
  - Classroom management (`routers/classroom.py`), student roster enrollment via code, assignment creation with due dates (`routers/assignments.py`), and OCR image-to-text assignment ingestion (`routers/teacher.py`).
  - Teacher analytics dashboard (`routers/v2_teacher_analytics.py`) calculates classroom reading trends, accuracy distribution, student intervention recommendations, and individual learner progress drill-downs.
- **Identified Gaps:**
  - **Downloadable Reports are Completely Missing:** There are no endpoints in `v2_teacher_analytics.py` or `teacher.py` for exporting student or classroom data to CSV, Excel, or PDF.
  - **Frontend Export UI Missing:** `frontend/src/pages/teacher/ClassroomDetailPage.jsx` and `StudentDetailPage.jsx` have no "Download Report", "Export CSV", or "Print IEP Summary" buttons.

### 3.4 Requirement 4: Parent Dashboard
- **Existing Implementation:**
  - `routers/v2_parent.py` implements a secure 3-step link model: child generates 6-digit invitation code (48-hour expiration, single-use, cryptographically generated), parent submits code to link, student or admin approves/revokes.
  - `services/parent/parent_service.py` formats student reading metrics into parent-appropriate, encouraging home summaries with concrete offline home practice activities (e.g., "Paired reading with bedtime stories").
  - Role-based authorization ensures parents can strictly view only their explicitly linked children.
- **Identified Gaps:**
  - None. Requirement is **Complete** and covered by 42 test cases in `test_phase10_parent_portal.py`.

### 3.5 Requirement 5: Gamification
- **Existing Implementation:**
  - Complete point economy implemented in `services/learning/gamification_service.py` with idempotent reward event ledger (`reward_events` collection).
  - Daily streaks with UTC midnight grace periods, anti-gaming safeguards (capping points per activity, preventing duplicate claims).
  - Badges catalog (`badge_definitions`) and milestone progression bar in `frontend/src/pages/student/RewardsPage.jsx`.
- **Identified Gaps:**
  - **Educational Games are Missing:** The requirement specifies *"educational games"*. In `gamification_service.py`, there are catalog references and badge criteria mentioning games (e.g., "Word Hunter", "Phoneme Master"), but there are **no playable mini-games** in the frontend or backend (e.g., phonics matching, letter reversal sorting, rhyming games).

### 3.6 Requirement 6: Accessibility
- **Existing Implementation:**
  - Global `AccessibilityContext.jsx` manages user preferences persisted to backend (`routers/v2_accessibility.py`) and cached in `localStorage`.
  - Supports OpenDyslexic, Lexend, Comic Sans, and system sans-serif fonts.
  - Granular control over letter spacing (`tracking-wide`, `tracking-widest`), line height (`leading-relaxed`, `leading-loose`), and word spacing.
  - Full-screen visual tint overlays (amber, rose, mint, lavender, blue) to mitigate scotopic sensitivity / Meares-Irlen syndrome.
  - Dynamic Reading Ruler with customizable height, opacity, and mouse/touch tracking.
  - High-contrast color modes (dark mode, cream/sepia, yellow-on-black).
- **Identified Gaps:**
  - None. Requirement is **Complete** and verified across 34 tests in `test_phase5_accessibility.py`.

### 3.7 Requirement 7: Offline Mode
- **Existing Implementation:**
  - Backend contains `services/offline_simplifier.py` which uses local heuristics (Dale-Chall word lists, sentence splitters) when external AI APIs are unreachable.
  - `services/learning/tutor_service.py` provides deterministic fallback responses for offline/degraded operation.
- **Identified Gaps:**
  - **No Progressive Web App (PWA) Manifest or Service Worker:** Neither `frontend/index.html` nor `frontend/src/main.jsx` registers a Service Worker. Asset caching (`sw.js` or Workbox) is missing.
  - **No Client-Side Offline Lesson Cache:** Lessons and reading passages cannot be loaded or completed without an active network connection.
  - **No Offline Progress Queue & Sync Engine:** If a student completes an exercise offline, the attempt is lost on page refresh or browser close. There is no IndexedDB write-ahead log or safe background synchronization queue when connectivity returns.

### 3.8 Requirement 8: Multilingual Learning
- **Existing Implementation:**
  - UI language selector supporting English (`en`), Hindi (`hi`), and Marathi (`mr`).
  - Passages collection supports `language` field (`en`, `hi`, `mr`).
  - Syllabification algorithm in `services/learning/reading_service.py` handles Devanagari Unicode conjuncts and matras (virama ligature splitting).
- **Identified Gaps:**
  - **Content Imbalance:** Seed database contains 15+ English reading passages across levels 1 to 5, but only 2 introductory passages each for Marathi and Hindi.
  - **Speech Analysis Phoneme Alignment:** `backend/services/learning/speech_analysis.py` uses English ARPAbet/CMUdict phoneme mappings; Hindi and Marathi phoneme diffs fallback to naive character-level Levenshtein matching without phonetic awareness.

### 3.9 Requirement 9: AI Tutor
- **Existing Implementation:**
  - `routers/v2_tutor.py` and `services/learning/tutor_service.py` generate pedagogical, Socratic hints tailored to the student's reading level.
  - Contextual grounding via `tutor_context.py` injects the student's current reading passage, recent stumbling words, and grade level into prompt templates.
  - Grounding validation rejects clinical diagnoses, medical advice, or ungrounded claims.
  - Heuristic offline fallback generator produces structured responses when Gemini API keys are unconfigured or unavailable.
- **Identified Gaps:**
  - **Speech Input (STT) Missing on Tutor Screen:** While `ReadingCoachPage.jsx` has Web Speech API microphone integration for reading aloud, `TutorPage.jsx` only accepts typed text input. For students with severe dysgraphia or dyslexia, typing queries to the tutor is a major barrier.

### 3.10 Requirement 10: Production & Child-Data Safety
- **Existing Implementation:**
  - Strict role-based access control (`student`, `teacher`, `parent`, `admin`) enforced via FastAPI dependencies (`deps/deps.py`).
  - Sliding-window in-memory and Redis-capable rate limiting (`services/auth_rate_limiter.py`) on authentication endpoints.
  - Zero raw audio persistence policy: audio streams sent for speech analysis are processed in memory and immediately discarded; only derived aggregate metrics (WPM, accuracy score, error phoneme tags) are stored.
  - Production-ready authentication with email verification, token hashing, and password recovery (`commit 73ae5c0`).
- **Identified Gaps:**
  - **Child Privacy / COPPA Parental Consent:** COPPA and GDPR-K require verifiable parental consent before collecting personal data from children under 13. Currently, students can register directly with an email address without a parent consent verification gate.
  - **Right to Erasure (Account Deletion):** Neither student nor parent portals feature an account deletion / data purge workflow to wipe learner profiles, reading recordings, and history from MongoDB.
  - **Automated Data Retention Cleanup:** No background cron or Celery/APScheduler task exists to prune stale audit logs, expired verification tokens, or unlinked session logs.

---

## 4. Redundancy & Component Reuse Opportunities

During the audit, the following duplicate and redundant structures were identified across V1 legacy code and V2 services:

1. **Dual Reading Models (`ReadingPassage` vs. `Passage`):**
   - V1 legacy routes in `routers/reading.py` use a minimal dictionary passage structure, while V2 routes in `routers/v2_reading.py` utilize the schema-validated `ReadingPassage` Pydantic model with multilingual fields and syllable mappings.
   - *Recommendation:* Consolidate `routers/reading.py` into `routers/v2_reading.py` using backward-compatible aliases.
2. **Speech Recognition Duplication:**
   - `ReadingCoach.jsx` has a custom Web Speech API hook, while `useSpeechRecognition.js` in `src/hooks/` contains a nearly identical implementation.
   - *Recommendation:* Deprecate the inline implementation in `ReadingCoach.jsx` and standardize on `hooks/useSpeechRecognition.js`.
3. **Analytics Aggregations:**
   - Both `routers/progress.py` and `routers/v2_learning_insights.py` calculate average WPM and accuracy over 7-day windows using separate aggregation pipelines.
   - *Recommendation:* Standardize on `services/learning/learning_insights_service.py` as the single source of truth for learner metrics.

---

## 5. Security, Privacy, Accessibility, and Data-Integrity Risks

### 5.1 Child Privacy & Regulatory Compliance Risks (High Severity)
- **Risk:** COPPA / GDPR-K Non-Compliance for Under-13 Accounts.
- **Vulnerability:** Students can self-register without verifiable parental consent. Storing student name, email, and reading recordings without an explicit consent record introduces legal compliance liability in educational jurisdictions.
- **Remediation:** Introduce a `parental_consent_verified` boolean in `users` collection. For student accounts, require linking a parent email or school authorization code before unlocking open-ended features. Provide a self-service "Delete My Child's Data" action.

### 5.2 Teacher Data Export Vulnerability (Medium Severity)
- **Risk:** Unauthenticated / Insecure CSV Injection.
- **Vulnerability:** When implementing the missing Teacher CSV export, unescaped student names or notes could lead to Formula Injection (CSV Injection) in Excel/Google Sheets.
- **Remediation:** Prepend single quotes or strip leading `=`, `+`, `-`, `@` characters before generating downloadable files.

### 5.3 Offline Synchronization Race Conditions (Medium Severity)
- **Risk:** Data Overwrite on Reconnection.
- **Vulnerability:** If an offline progress sync queue is added without vector clocks or idempotency keys, replaying multiple offline attempts could corrupt streaks or award duplicate gamification points.
- **Remediation:** Leverage the existing idempotent `reward_events` transaction pattern in `gamification_service.py` by requiring client-generated UUID idempotency keys for all offline sync payloads.

### 5.4 Audio & TTS Accessibility Consistency (Low Severity)
- **Risk:** Inconsistent Client TTS across Operating Systems.
- **Vulnerability:** Chrome on Windows, Safari on iOS, and Android Chrome produce radically different voice quality and syllable cadence with `speechSynthesis`.
- **Remediation:** Provide standard fallback Web Audio API phonetic tone beeps or backend-generated neural TTS audio streams for core pronunciation models.

---

## 6. Prioritized Implementation Roadmap with Dependencies

```mermaid
flowchart TD
    A[Audit Review & Approval] --> B[Phase 1: Critical Missing Endpoints & Safety]
    B --> B1[Teacher Report Downloads CSV/PDF]
    B --> B2[COPPA Parent Consent & Account Deletion]
    B --> B3[AI Tutor Voice Input STT]
    B --> C[Phase 2: Core Learning Experience Gaps]
    C --> C1[Difficult Words Flashcard Practice Deck]
    C --> C2[Playable Phonics Mini-Games]
    C --> C3[Marathi & Hindi Passage Library Expansion]
    C --> D[Phase 3: Offline Mode Architecture]
    D --> D1[Vite PWA & Workbox Service Worker]
    D --> D2[IndexedDB Offline Lesson & Attempt Cache]
    D --> D3[Idempotent Background Sync Engine]
```

### Phase 1: High Priority / Critical Functional & Compliance Gaps (Target: Sprint 1)
1. **Teacher Report Download Service:**
   - Add endpoint `GET /api/v2/teacher/analytics/classrooms/{id}/export?format=csv` in `backend/routers/v2_teacher_analytics.py`.
   - Add "Download Classroom Report (CSV)" and "Export Student Report" buttons in `ClassroomDetailPage.jsx` and `StudentDetailPage.jsx`.
2. **Child Data Safety & Right to Erasure:**
   - Add `DELETE /api/users/me` and `DELETE /api/v2/parent/children/{id}` with cascading deletion of `reading_sessions`, `activity_attempts`, and `gamification_profiles`.
   - Add Parental Consent flag and verification email workflow during child registration.
3. **AI Tutor Voice Input (Speech-to-Text):**
   - Integrate `hooks/useSpeechRecognition.js` into `frontend/src/pages/student/TutorPage.jsx` so students can speak their questions directly to the tutor.

### Phase 2: Learning Experience Enhancements (Target: Sprint 2)
1. **Standalone Difficult-Word Practice Mode:**
   - Create `GET /api/v2/reading/difficult-words/practice-deck` in `v2_reading.py`.
   - Create `DifficultWordFlashcards.jsx` component allowing spaced repetition review of stumbled words with syllable breakdowns and audio replay.
2. **Playable Educational Mini-Games:**
   - Implement "Sound Match" (phoneme-grapheme matching) and "Rhyme Finder" mini-game components in `frontend/src/features/games/`.
   - Connect game completion to `POST /api/v2/gamification/events` for point awards.
3. **Multilingual Content Expansion:**
   - Author and seed 10+ Level 2–5 reading passages in Marathi and Hindi with verified syllable annotations.

### Phase 3: Offline Mode & Progressive Web App (Target: Sprint 3)
1. **Vite PWA Plugin & Service Worker:**
   - Add `vite-plugin-pwa` to frontend; configure precaching for UI assets and open-source dyslexia fonts (`OpenDyslexic`, `Lexend`).
2. **IndexedDB Local Storage:**
   - Cache downloaded reading passages and student accessibility profiles locally via `idb-keyval` or `Dexie.js`.
3. **Offline Sync Queue:**
   - Store offline session attempts in IndexedDB; sync via `POST /api/v2/reading/sync-offline` when `navigator.onLine` fires, utilizing idempotent keys.

---

## 7. Regression-Test Plan Preserving Existing Functionality

To guarantee that new implementations do not compromise the existing 441 passing tests or break current V1/V2 features, the following regression testing protocol must be executed before and after every phase.

### 7.1 Automated Pytest Regression Suites (Backend)
All backend tests must be run using:
```bash
cd backend
pytest -v --tb=short
```

| Test Suite File | Test Count | Scope Verified | Critical Invariants to Preserve |
|:---|:---:|:---|:---|
| `tests/test_auth_flow.py` | 22 | Authentication & Registration | JWT token validation, rate limiting, password recovery, session isolation |
| `tests/test_phase2_personal_ai_tutor.py` | 33 | AI Tutor Engine | Socratic grounding, prompt injection resistance, offline fallback response |
| `tests/test_phase3_reading_coach.py` | 28 | Reading Coach API | Syllable breakdown, WPM calculation, phoneme alignment, passage retrieval |
| `tests/test_phase4_multilingual.py` | 26 | Multilingual & Phonetics | Devanagari Unicode conjunct parsing, language header resolution |
| `tests/test_phase5_accessibility.py` | 34 | Accessibility Profiles | Font/spacing validation, color tint codes, contrast ratio compliance |
| `tests/test_phase6_learning_insights.py` | 37 | Learning Insights Analytics | Time-window aggregation (7d/30d/90d), non-clinical terminology rules |
| `tests/test_phase7_teacher_analytics.py` | 31 | Teacher Dashboard & Rosters | RBAC classroom authorization, cross-teacher access prevention (403) |
| `tests/test_phase8_intervention_effectiveness.py` | 44 | Interventions & Baselines | Baseline immutability, metric comparisons, goal lifecycle state transitions |
| `tests/test_phase9_gamification.py` | 39 | Gamification & Rewards | Idempotent point awards, UTC midnight streak calculations, anti-cheating |
| `tests/test_phase10_parent_portal.py` | 42 | Parent-Child Linking | 48h invitation code expiry, single-use claim, link revocation, RBAC |
| Remaining Core/Unit Tests | 105 | Database, Models, Utils | MongoDB motor transactions, dependency injection, CORS settings |
| **Total Test Count** | **441** | **Full Backend Surface** | **Zero test failures allowed during gap implementation** |

### 7.2 Frontend Verification & Linting
Run frontend validation from `frontend/`:
```bash
npm run lint
npm run build
```
Verify zero lint warnings and zero TypeScript/Vite bundling errors.

### 7.3 Manual End-to-End Regression Matrix

| User Role | User Journey / Workflow | Pass Criteria |
|:---|:---|:---|
| **Student** | Login -> Student Home -> Start Reading Session -> Complete Reading | Highlighting tracks voice; difficult words recorded; points and streak increment on completion. |
| **Student** | Open Accessibility Modal -> Change Font to OpenDyslexic -> Set Amber Tint | Entire app adopts font immediately; amber tint overlay stays active across route navigation; settings persist upon page refresh. |
| **Student** | Open AI Tutor -> Send question regarding reading passage | Tutor responds with encouraging, Socratic hint grounded in the active passage without clinical diagnoses. |
| **Teacher** | Login -> View Classrooms -> Select Student -> View Reading Trends | Student metrics load with accurate 30-day graphs; non-classroom students cannot be viewed; OCR passage upload creates assignment. |
| **Parent** | Login -> Claim Child Code -> View Home Summary -> Revoke Link | Child metrics reflect active sessions; suggested home activities appear; revoking immediately terminates data access. |

---

## 8. Conclusion & Sign-Off Checklist

- [x] **Full 10-requirement gap analysis completed.**
- [x] **All findings cited with authentic repository file paths, endpoints, and test suites.**
- [x] **Zero changes made to application code or dependencies during audit.**
- [x] **Roadmap and regression plan ready for architectural sign-off.**

*Report compiled and verified against DyslexAid V2 codebase.*
