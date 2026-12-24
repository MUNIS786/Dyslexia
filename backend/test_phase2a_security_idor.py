"""
backend/test_phase2a_security_idor.py — Phase 2A Security & IDOR Remediation Regression Suite.

Covers:
A. Speech Analysis IDOR (student isolation, teacher classroom check, sessionId + learnerId binding)
B. AI Tutor Context IDOR (student, classroom-verified teacher, verified parent, cross-classroom block)
C. Parent Request Rejection Authorization (authorized teacher, unauthorized teacher, student impersonation)
D. Atomic Invitation Claims (valid, expired, reused, concurrent race safety)
E. Hardened Notification SSE Authentication (single-use ticket, raw JWT query block, disabled/invalidated/expired)
F. Optional Authentication Hardening & AI PII Minimization (protected routes reject anonymous, public routes work)
"""
import asyncio
import copy
import hashlib
import logging
import time
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from main import app
from core.config import settings
from core.logging_config import RedactingFilter
from database.database import _ensure_ttl_index
from deps.deps import get_current_user, get_current_user_optional, make_token
from models.v2_tutor import TutorContext
from routers.notifications import _authenticate_sse_request
from services.account_deletion_service import (
    _cleanup_student_records,
    _cleanup_parent_records,
    _cleanup_teacher_records,
)
from services.auth_rate_limiter import AuthRateLimiter
from services.learning.speech_analysis import get_speech_analysis_for_session
from services.parent.parent_service import claim_invitation_code


class AtomicMockCollection:
    """In-memory async collection supporting atomic conditional update_one."""

    def __init__(self, docs=None):
        self.docs = copy.deepcopy(docs or [])
        self.insert_calls = []

    def _matches(self, doc, query):
        for k, v in query.items():
            if k == "$or":
                if not any(self._matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                val = doc.get(k)
                if "$gte" in v:
                    target = v["$gte"]
                    if val is None:
                        return False
                    # Mirror MongoDB BSON type-bracketing for Date vs numeric comparisons
                    if isinstance(val, datetime) != isinstance(target, datetime):
                        return False
                    if val < target:
                        return False
                if "$in" in v:
                    if val not in v["$in"]:
                        return False
            else:
                if doc.get(k) != v:
                    return False
        return True

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if self._matches(doc, query):
                res = copy.deepcopy(doc)
                if projection and projection.get("_id") == 0:
                    res.pop("_id", None)
                return res
        return None

    async def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))
        self.insert_calls.append(copy.deepcopy(doc))
        return MagicMock(inserted_id="mock-id")

    async def update_one(self, query, update):
        for doc in self.docs:
            if self._matches(doc, query):
                for sk, sv in (update.get("$set") or {}).items():
                    doc[sk] = sv
                return MagicMock(matched_count=1, modified_count=1)
        return MagicMock(matched_count=0, modified_count=0)

    def find(self, query, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if self._matches(d, query)]
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=matched)
        return cursor

    async def count_documents(self, query):
        return sum(1 for d in self.docs if self._matches(d, query))


class Phase2ASecurityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        AuthRateLimiter.reset()
        AuthRateLimiter.set_enabled(False)
        app.dependency_overrides.clear()

        self.student_a = {
            "id": "student-A",
            "name": "Aarav Sharma",
            "email": "aarav@school.org",
            "role": "student",
            "classroomJoined": "CLASS-A",
            "disabled": False,
            "token_version": 1,
            "languages": ["english"],
            "readingProfile": {"type": "Phonological Dyslexia", "level": "moderate", "score": 55},
        }
        self.student_b = {
            "id": "student-B",
            "name": "Rohan Verma",
            "email": "rohan@school.org",
            "role": "student",
            "classroomJoined": "CLASS-B",
            "disabled": False,
            "token_version": 1,
        }
        self.teacher_a = {
            "id": "teacher-A",
            "name": "Ms. Anjali",
            "email": "anjali@school.org",
            "role": "teacher",
            "classroomCode": "CLASS-A",
            "disabled": False,
            "token_version": 1,
        }
        self.teacher_b = {
            "id": "teacher-B",
            "name": "Mr. Vikram",
            "email": "vikram@school.org",
            "role": "teacher",
            "classroomCode": "CLASS-B",
            "disabled": False,
            "token_version": 1,
        }
        self.teacher_no_class = {
            "id": "teacher-none",
            "name": "New Teacher",
            "email": "newteacher@school.org",
            "role": "teacher",
            "classroomCode": None,
            "disabled": False,
            "token_version": 1,
        }
        self.parent_a = {
            "id": "parent-A",
            "name": "Meera Sharma",
            "email": "meera@home.org",
            "role": "parent",
            "disabled": False,
            "token_version": 1,
        }
        self.parent_b = {
            "id": "parent-B",
            "name": "Other Parent",
            "email": "other@home.org",
            "role": "parent",
            "disabled": False,
            "token_version": 1,
        }

    def tearDown(self):
        app.dependency_overrides.clear()
        AuthRateLimiter.reset()

    # ─── A. Speech Analysis IDOR ──────────────────────────────────────────────

    def test_speech_analysis_student_access_own_session(self):
        analysis_doc = {
            "analysisId": "an-a1",
            "sessionId": "sess-A",
            "learnerId": "student-A",
            "wordAccuracy": 92.0,
        }
        speech_col = AtomicMockCollection([analysis_doc])
        users_col = AtomicMockCollection([self.student_a, self.student_b])

        with patch.object(settings, "V2_READING_COACH", True), \
             patch.object(settings, "V2_SPEECH_ANALYSIS", True), \
             patch("routers.v2_reading.db") as mock_router_db, \
             patch("services.learning.speech_analysis.db") as mock_svc_db:
            mock_router_db.users = users_col
            mock_svc_db.speech_reading_analyses = speech_col
            app.dependency_overrides[get_current_user] = lambda: self.student_a

            res = self.client.get("/api/v2/reading/speech/sessions/sess-A")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["analysis"]["learnerId"], "student-A")

    def test_speech_analysis_student_cannot_access_other_student_session(self):
        analysis_b = {
            "analysisId": "an-b1",
            "sessionId": "sess-B",
            "learnerId": "student-B",
            "wordAccuracy": 80.0,
        }
        speech_col = AtomicMockCollection([analysis_b])

        with patch.object(settings, "V2_READING_COACH", True), \
             patch.object(settings, "V2_SPEECH_ANALYSIS", True), \
             patch("services.learning.speech_analysis.db") as mock_svc_db:
            mock_svc_db.speech_reading_analyses = speech_col
            app.dependency_overrides[get_current_user] = lambda: self.student_a

            # Direct sessionId probe without student_id returns 404 (no leak)
            res_direct = self.client.get("/api/v2/reading/speech/sessions/sess-B")
            self.assertEqual(res_direct.status_code, 404)

            # Querying with student_id=student-B returns 403
            res_param = self.client.get("/api/v2/reading/speech/sessions/sess-B?student_id=student-B")
            self.assertEqual(res_param.status_code, 403)

    def test_speech_analysis_teacher_enrolled_student_allowed(self):
        analysis_a = {
            "analysisId": "an-a1",
            "sessionId": "sess-A",
            "learnerId": "student-A",
            "wordAccuracy": 91.5,
        }
        speech_col = AtomicMockCollection([analysis_a])
        users_col = AtomicMockCollection([self.student_a, self.student_b])

        with patch.object(settings, "V2_READING_COACH", True), \
             patch.object(settings, "V2_SPEECH_ANALYSIS", True), \
             patch("routers.v2_reading.db") as mock_router_db, \
             patch("services.learning.speech_analysis.db") as mock_svc_db:
            mock_router_db.users = users_col
            mock_svc_db.speech_reading_analyses = speech_col
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a

            res = self.client.get("/api/v2/reading/speech/sessions/sess-A?student_id=student-A")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["analysis"]["analysisId"], "an-a1")

    def test_speech_analysis_teacher_idor_cross_classroom_and_session_swap_blocked(self):
        analysis_b = {
            "analysisId": "an-b1",
            "sessionId": "sess-B",
            "learnerId": "student-B",
            "wordAccuracy": 75.0,
        }
        speech_col = AtomicMockCollection([analysis_b])
        unenrolled_student = {
            "id": "student-C",
            "name": "Unenrolled",
            "role": "student",
            "classroomJoined": None,
        }
        users_col = AtomicMockCollection([self.student_a, self.student_b, unenrolled_student])

        with patch.object(settings, "V2_READING_COACH", True), \
             patch.object(settings, "V2_SPEECH_ANALYSIS", True), \
             patch("routers.v2_reading.db") as mock_router_db, \
             patch("services.learning.speech_analysis.db") as mock_svc_db:
            mock_router_db.users = users_col
            mock_svc_db.speech_reading_analyses = speech_col

            # 1. Teacher A requests student-B from CLASS-B -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a
            res_other_student = self.client.get("/api/v2/reading/speech/sessions/sess-B?student_id=student-B")
            self.assertEqual(res_other_student.status_code, 403)

            # 2. Teacher A supplies enrolled student-A + foreign sessionId sess-B -> 404 (not leaked!)
            res_swapped_session = self.client.get("/api/v2/reading/speech/sessions/sess-B?student_id=student-A")
            self.assertEqual(res_swapped_session.status_code, 404)

            # 3. Teacher with classroomCode=None cannot match student with classroomJoined=None -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_no_class
            res_no_class = self.client.get("/api/v2/reading/speech/sessions/sess-B?student_id=student-C")
            self.assertEqual(res_no_class.status_code, 403)

    # ─── B. AI Tutor Context IDOR ─────────────────────────────────────────────

    @patch("routers.v2_tutor.build_tutor_context", new_callable=AsyncMock)
    def test_tutor_context_authorization_matrix(self, mock_ctx):
        mock_ctx.return_value = TutorContext(learnerId="student-A", displayName="Aarav", learningLevel=2)
        users_col = AtomicMockCollection([self.student_a, self.student_b])
        links_col = AtomicMockCollection([
            {"id": "lnk-1", "parentId": "parent-A", "studentId": "student-A", "status": "active"},
            {"id": "lnk-2", "parentId": "parent-B", "studentId": "student-A", "status": "revoked"},
        ])

        with patch.object(settings, "V2_AI_TUTOR", True), \
             patch("routers.v2_tutor.db") as mock_tutor_db, \
             patch("services.parent.parent_service.db") as mock_parent_db:
            mock_tutor_db.users = users_col
            mock_parent_db.parent_links = links_col

            # 1. Student accesses own context -> 200
            app.dependency_overrides[get_current_user] = lambda: self.student_a
            self.assertEqual(self.client.get("/api/v2/tutor/context").status_code, 200)

            # 2. Student cannot access another student's context -> 403
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-B").status_code, 403)

            # 3. Teacher A accesses enrolled student-A -> 200
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-A").status_code, 200)

            # 4. Teacher A cannot access CLASS-B student-B -> 403
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-B").status_code, 403)

            # 5. Teacher with no classroomCode cannot access student -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_no_class
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-A").status_code, 403)

            # 6. Verified active parent-A accesses linked student-A -> 200
            app.dependency_overrides[get_current_user] = lambda: self.parent_a
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-A").status_code, 200)

            # 7. Unlinked/revoked parent-B cannot access student-A -> 403
            app.dependency_overrides[get_current_user] = lambda: self.parent_b
            self.assertEqual(self.client.get("/api/v2/tutor/context?learnerId=student-A").status_code, 403)

    # ─── C. Parent Request Rejection Authorization ────────────────────────────

    def test_parent_request_rejection_authorization(self):
        pending_req = {
            "id": "req-100",
            "parentId": "parent-A",
            "studentId": "student-A",
            "studentName": "Aarav Sharma",
            "status": "pending",
        }
        users_col = AtomicMockCollection([self.student_a, self.student_b])

        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.users = users_col

            # 1. Unauthorized teacher B (different classroom) cannot reject -> 403
            mock_db.parent_links = AtomicMockCollection([pending_req])
            app.dependency_overrides[get_current_user] = lambda: self.teacher_b
            res_unauth_teacher = self.client.post("/api/v2/parent/student/requests/req-100/reject")
            self.assertEqual(res_unauth_teacher.status_code, 403)
            self.assertEqual(mock_db.parent_links.docs[0]["status"], "pending")

            # 2. Teacher with no classroomCode cannot reject -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_no_class
            res_no_class = self.client.post("/api/v2/parent/student/requests/req-100/reject")
            self.assertEqual(res_no_class.status_code, 403)

            # 3. Student B cannot impersonate teacher or reject student A's request -> 403
            app.dependency_overrides[get_current_user] = lambda: self.student_b
            res_other_student = self.client.post("/api/v2/parent/student/requests/req-100/reject")
            self.assertEqual(res_other_student.status_code, 403)

            # 4. Student A attempting to spoof role="teacher" in body is ignored; authorized teacher A succeeds
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a
            res_auth_teacher = self.client.post(
                "/api/v2/parent/student/requests/req-100/reject",
                json={"student_id": "student-B"},
            )
            self.assertEqual(res_auth_teacher.status_code, 200)
            self.assertEqual(mock_db.parent_links.docs[0]["status"], "rejected")

    # ─── D. Atomic Invitation Claims ──────────────────────────────────────────

    async def test_atomic_invitation_claim_and_concurrency(self):
        code = "PLC-RACE-1234"
        code_hash = hashlib.sha256("PLCRACE1234".encode("utf-8")).hexdigest()
        now = int(time.time())

        inv_doc = {
            "id": "inv-race-1",
            "codeHash": code_hash,
            "studentId": "student-A",
            "studentName": "Aarav Sharma",
            "status": "active",
            "expiresAt": now + 3600,
        }

        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_doc])
            mock_db.parent_links = AtomicMockCollection([])
            mock_db.notifications = AtomicMockCollection([])

            # Concurrent claims from two distinct parent accounts
            results = await asyncio.gather(
                claim_invitation_code(self.parent_a, code, "mother"),
                claim_invitation_code(self.parent_b, code, "father"),
                return_exceptions=True,
            )

            successes = [r for r in results if not isinstance(r, Exception)]
            failures = [r for r in results if isinstance(r, Exception)]
            self.assertEqual(len(successes), 1)
            self.assertEqual(len(failures), 1)
            self.assertEqual(len(mock_db.parent_links.docs), 1)
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "used")

            # Subsequent claim attempt on already-claimed invitation fails -> 400
            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.parent_b, code, "father")
            self.assertEqual(ctx.exception.status_code, 400)

    async def test_expired_invitation_rejected(self):
        code = "PLC-EXPD-9999"
        code_hash = hashlib.sha256("PLCEXPD9999".encode("utf-8")).hexdigest()
        inv_doc = {
            "id": "inv-exp-1",
            "codeHash": code_hash,
            "studentId": "student-A",
            "studentName": "Aarav Sharma",
            "status": "active",
            "expiresAt": int(time.time()) - 10,
        }
        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_doc])
            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.parent_a, code, "mother")
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "expired")

    # ─── E. Hardened Notification SSE Authentication ──────────────────────────

    def test_sse_ticket_lifecycle_and_account_invalidation(self):
        users_col = AtomicMockCollection([self.student_a])
        tickets_col = AtomicMockCollection([])
        notifs_col = AtomicMockCollection([])

        with patch("database.database.db") as mock_deps_db, \
             patch("routers.notifications.db") as mock_notif_db:
            mock_deps_db.users = users_col
            mock_notif_db.users = users_col
            mock_notif_db.sse_tickets = tickets_col
            mock_notif_db.notifications = notifs_col

            valid_jwt = make_token(self.student_a["id"], token_version=1)

            # 1. Query-string JWT (?token=...) is explicitly rejected -> 401
            res_raw_jwt = self.client.get(f"/api/notifications/stream?token={valid_jwt}")
            self.assertEqual(res_raw_jwt.status_code, 401)

            # 2. Obtain single-use ticket via Authorization header
            res_ticket = self.client.post(
                "/api/notifications/stream-ticket",
                headers={"Authorization": f"Bearer {valid_jwt}"},
            )
            self.assertEqual(res_ticket.status_code, 200)
            ticket = res_ticket.json()["ticket"]

            # Make stream exit cleanly after checking auth by ending loop on sleep
            with patch("routers.notifications.asyncio.sleep", side_effect=asyncio.CancelledError):
                res_stream = self.client.get(f"/api/notifications/stream?ticket={ticket}")
                self.assertEqual(res_stream.status_code, 200)
                self.assertIn("text/event-stream", res_stream.headers["content-type"])

            # 3. Reusing single-use ticket is rejected -> 401
            res_reuse = self.client.get(f"/api/notifications/stream?ticket={ticket}")
            self.assertEqual(res_reuse.status_code, 401)

            # 4. Expired ticket is rejected -> 401
            expired_raw = "expired-ticket-123"
            tickets_col.docs.append({
                "id": "t-exp",
                "ticketHash": hashlib.sha256(expired_raw.encode("utf-8")).hexdigest(),
                "userId": self.student_a["id"],
                "tokenVersion": 1,
                "expiresAt": int(time.time()) - 5,
                "used": False,
            })
            self.assertEqual(self.client.get(f"/api/notifications/stream?ticket={expired_raw}").status_code, 401)

            # 5. Bumped token_version invalidates both existing JWT and unconsumed ticket -> 401
            pre_bump_ticket_res = self.client.post(
                "/api/notifications/stream-ticket",
                headers={"Authorization": f"Bearer {valid_jwt}"},
            )
            pre_bump_ticket = pre_bump_ticket_res.json()["ticket"]
            users_col.docs[0]["token_version"] = 2

            self.assertEqual(
                self.client.post("/api/notifications/stream-ticket", headers={"Authorization": f"Bearer {valid_jwt}"}).status_code,
                401,
            )
            self.assertEqual(self.client.get(f"/api/notifications/stream?ticket={pre_bump_ticket}").status_code, 401)

            # 6. Disabled account is rejected -> 403
            v2_jwt = make_token(self.student_a["id"], token_version=2)
            pre_disable_ticket = self.client.post(
                "/api/notifications/stream-ticket",
                headers={"Authorization": f"Bearer {v2_jwt}"},
            ).json()["ticket"]
            users_col.docs[0]["disabled"] = True

            self.assertEqual(
                self.client.post("/api/notifications/stream-ticket", headers={"Authorization": f"Bearer {v2_jwt}"}).status_code,
                403,
            )
            self.assertEqual(self.client.get(f"/api/notifications/stream?ticket={pre_disable_ticket}").status_code, 403)

    # ─── F. Optional Authentication & AI PII Minimization ─────────────────────

    def test_protected_student_endpoints_reject_anonymous_while_public_work(self):
        # Protected routes reject anonymous calls (401)
        self.assertEqual(self.client.post("/api/chat", json={"message": "Hi"}).status_code, 401)
        self.assertEqual(self.client.post("/api/simplify", json={"text": "Hello world"}).status_code, 401)
        self.assertEqual(self.client.post("/api/convert-notes", json={"text": "Note text"}).status_code, 401)
        self.assertEqual(self.client.post("/api/screening", json={"answers": []}).status_code, 401)
        self.assertEqual(self.client.post("/api/dyslexia-test/submit", json={"answers": []}).status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/scan",
                files={"file": ("note.png", b"fake", "image/png")},
                data={"language": "english"},
            ).status_code,
            401,
        )

        # Genuinely public endpoints remain accessible without authentication
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/version").status_code, 200)
        self.assertEqual(self.client.get("/api/dyslexia-test/questions").status_code, 200)
        self.assertEqual(self.client.get("/api/v2/multilingual/languages").status_code, 200)

    async def test_optional_helper_rejects_disabled_and_invalidated_users(self):
        users_col = AtomicMockCollection([self.student_a])
        with patch("database.database.db") as mock_db:
            mock_db.users = users_col
            tok = make_token(self.student_a["id"], token_version=1)

            # Active user resolves
            user = await get_current_user_optional(f"Bearer {tok}")
            self.assertIsNotNone(user)

            # Bumped token_version returns None
            users_col.docs[0]["token_version"] = 2
            self.assertIsNone(await get_current_user_optional(f"Bearer {tok}"))

            # Disabled user returns None
            tok2 = make_token(self.student_a["id"], token_version=2)
            users_col.docs[0]["disabled"] = True
            self.assertIsNone(await get_current_user_optional(f"Bearer {tok2}"))

    @patch("routers.chat._call_gemini", new_callable=AsyncMock)
    def test_chat_omits_student_name_pii_from_external_ai_prompt(self, mock_gemini):
        mock_gemini.return_value = "Here is a helpful tip."
        users_col = AtomicMockCollection([self.student_a])
        with patch("database.database.db") as mock_db:
            mock_db.users = users_col
            tok = make_token(self.student_a["id"], token_version=1)
            res = self.client.post(
                "/api/chat",
                json={"message": "Help me read"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(res.status_code, 200)
            mock_gemini.assert_awaited_once()
            _, sent_system = mock_gemini.call_args[0]
            self.assertNotIn("Aarav Sharma", sent_system)
            self.assertIn("Phonological Dyslexia", sent_system)

    # ─── G. Phase 2A.1 TTL Index, Recovery, Concurrency & Cleanup ─────────────

    async def test_ensure_ttl_index_creates_replaces_and_is_idempotent(self):
        # 1. Missing index -> creates TTL index with expireAfterSeconds=0
        col_empty = MagicMock()
        col_empty.name = "sse_tickets"
        col_empty.index_information = AsyncMock(return_value={
            "_id_": {"key": [("_id", 1)]},
            "ticketHash_1": {"key": [("ticketHash", 1)], "unique": True},
        })
        col_empty.drop_index = AsyncMock()
        col_empty.create_index = AsyncMock()

        await _ensure_ttl_index(col_empty, "expiresAt", expire_after_seconds=0)
        col_empty.drop_index.assert_not_called()
        col_empty.create_index.assert_awaited_once_with([("expiresAt", 1)], expireAfterSeconds=0)

        # 2. Existing non-TTL index -> drops ONLY expiresAt_1 and recreates with TTL
        col_regular = MagicMock()
        col_regular.name = "sse_tickets"
        col_regular.index_information = AsyncMock(return_value={
            "_id_": {"key": [("_id", 1)]},
            "ticketHash_1": {"key": [("ticketHash", 1)], "unique": True},
            "userId_1": {"key": [("userId", 1)]},
            "expiresAt_1": {"key": [("expiresAt", 1)]},
        })
        col_regular.drop_index = AsyncMock()
        col_regular.create_index = AsyncMock()

        await _ensure_ttl_index(col_regular, "expiresAt", expire_after_seconds=0)
        col_regular.drop_index.assert_awaited_once_with("expiresAt_1")
        col_regular.create_index.assert_awaited_once_with([("expiresAt", 1)], expireAfterSeconds=0)

        # 3. Existing matching TTL index -> no drop, no recreate (idempotent)
        col_ttl = MagicMock()
        col_ttl.name = "sse_tickets"
        col_ttl.index_information = AsyncMock(return_value={
            "_id_": {"key": [("_id", 1)]},
            "expiresAt_1": {"key": [("expiresAt", 1)], "expireAfterSeconds": 0},
        })
        col_ttl.drop_index = AsyncMock()
        col_ttl.create_index = AsyncMock()

        await _ensure_ttl_index(col_ttl, "expiresAt", expire_after_seconds=0)
        col_ttl.drop_index.assert_not_called()
        col_ttl.create_index.assert_not_called()

    async def test_sse_ticket_stores_utc_datetime_and_enforces_concurrent_single_use(self):
        users_col = AtomicMockCollection([self.student_a])
        tickets_col = AtomicMockCollection([])

        with patch("database.database.db") as mock_deps_db, \
             patch("routers.notifications.db") as mock_notif_db:
            mock_deps_db.users = users_col
            mock_notif_db.users = users_col
            mock_notif_db.sse_tickets = tickets_col

            valid_jwt = make_token(self.student_a["id"], token_version=1)
            res = self.client.post(
                "/api/notifications/stream-ticket",
                headers={"Authorization": f"Bearer {valid_jwt}"},
            )
            self.assertEqual(res.status_code, 200)
            raw_ticket = res.json()["ticket"]

            # Ticket stored hashed with timezone-aware UTC datetime expiresAt (MongoDB TTL requirement)
            self.assertEqual(len(tickets_col.docs), 1)
            stored = tickets_col.docs[0]
            self.assertEqual(
                stored["ticketHash"],
                hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest(),
            )
            self.assertIsInstance(stored["expiresAt"], datetime)
            self.assertEqual(stored["expiresAt"].tzinfo, timezone.utc)

            # Concurrent consumption: exactly one request succeeds, one receives 401
            results = await asyncio.gather(
                _authenticate_sse_request(ticket=raw_ticket, token=None, authorization=None),
                _authenticate_sse_request(ticket=raw_ticket, token=None, authorization=None),
                return_exceptions=True,
            )
            successes = [r for r in results if not isinstance(r, Exception)]
            failures = [r for r in results if isinstance(r, Exception)]
            self.assertEqual(len(successes), 1)
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0].status_code, 401)
            self.assertTrue(tickets_col.docs[0]["used"])

            # Expired UTC datetime ticket rejected immediately by application logic
            exp_raw = "expired-dt-ticket"
            tickets_col.docs.append({
                "id": "t-exp-dt",
                "ticketHash": hashlib.sha256(exp_raw.encode("utf-8")).hexdigest(),
                "userId": self.student_a["id"],
                "tokenVersion": 1,
                "expiresAt": datetime.now(timezone.utc) - timedelta(seconds=5),
                "used": False,
            })
            with self.assertRaises(Exception) as ctx:
                await _authenticate_sse_request(ticket=exp_raw, token=None, authorization=None)
            self.assertEqual(ctx.exception.status_code, 401)

    async def test_account_deletion_removes_sse_tickets(self):
        mock_db = MagicMock()
        mock_db.sse_tickets.delete_many = AsyncMock()
        mock_db.assignments.find.return_value.to_list = AsyncMock(return_value=[])
        for attr in (
            "learner_profiles", "learning_states", "activity_attempts",
            "adaptive_recommendations", "activity_launches", "reading_sessions",
            "speech_reading_analyses", "tutor_conversations", "gamification_summaries",
            "reward_events", "progress", "screening_results", "prediction_history",
            "daily_tasks", "ai_plans", "libraries", "accessibility_preferences",
            "user_accessibility_preferences", "user_language_preferences",
            "submissions", "teacher_notes", "interventions", "parent_links",
            "parent_invitations", "parent_requests", "notifications",
            "password_resets", "email_verifications", "classrooms",
            "assignments", "content_audit_logs", "consent_verification_challenges",
        ):
            getattr(mock_db, attr).delete_many = AsyncMock()

        await _cleanup_student_records("student-A", mock_db)
        mock_db.sse_tickets.delete_many.assert_awaited_with({"userId": "student-A"})

        await _cleanup_parent_records("parent-A", mock_db)
        mock_db.sse_tickets.delete_many.assert_awaited_with({"userId": "parent-A"})

        await _cleanup_teacher_records("teacher-A", "CLASS-A", mock_db)
        mock_db.sse_tickets.delete_many.assert_awaited_with({"userId": "teacher-A"})

    def test_logging_redacts_sse_ticket_values(self):
        filt = RedactingFilter()
        rec_qs = logging.LogRecord("test", logging.INFO, "", 0, "GET /api/notifications/stream?ticket=super_secret_ticket_123", None, None)
        filt.filter(rec_qs)
        self.assertNotIn("super_secret_ticket_123", rec_qs.msg)
        self.assertIn("ticket=[REDACTED]", rec_qs.msg)

        rec_json = logging.LogRecord("test", logging.INFO, "", 0, '{"ticket": "abc_secret_456"}', None, None)
        filt.filter(rec_json)
        self.assertNotIn("abc_secret_456", rec_json.msg)
        self.assertIn('"ticket": "[REDACTED]"', rec_json.msg)

    async def test_invitation_claim_recovery_on_duplicate_key_and_insert_failure(self):
        code = "PLC-RECV-4321"
        code_hash = hashlib.sha256("PLCRECV4321".encode("utf-8")).hexdigest()
        now = int(time.time())
        inv_doc = {
            "id": "inv-recv-1",
            "codeHash": code_hash,
            "studentId": "student-A",
            "studentName": "Aarav Sharma",
            "status": "active",
            "expiresAt": now + 3600,
            "usedAt": None,
            "usedByParentId": None,
        }

        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_doc])
            mock_db.parent_links = AtomicMockCollection([])
            mock_db.parent_links.insert_one = AsyncMock(side_effect=DuplicateKeyError("dup key"))
            mock_db.notifications = AtomicMockCollection([])

            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.parent_a, code, "mother")
            self.assertEqual(ctx.exception.status_code, 409)
            # Invitation MUST be restored to active so code is not unnecessarily burned
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "active")
            self.assertIsNone(mock_db.parent_invitations.docs[0]["usedByParentId"])
            self.assertIsNone(mock_db.parent_invitations.docs[0]["usedAt"])

            # Generic transient DB failure also restores invitation to active
            mock_db.parent_links.insert_one = AsyncMock(side_effect=RuntimeError("transient error"))
            with self.assertRaises(RuntimeError):
                await claim_invitation_code(self.parent_a, code, "mother")
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "active")

    async def test_invitation_claim_rejects_self_inactive_and_existing_non_active_link(self):
        code = "PLC-EDGE-5678"
        code_hash = hashlib.sha256("PLCEDGE5678".encode("utf-8")).hexdigest()
        now = int(time.time())

        # 1. Self-link rejected (403) without consuming invitation
        inv_active = {
            "id": "inv-edge-1",
            "codeHash": code_hash,
            "studentId": "student-A",
            "studentName": "Aarav Sharma",
            "status": "active",
            "expiresAt": now + 3600,
        }
        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_active])
            mock_db.parent_links = AtomicMockCollection([])
            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.student_a, code, "self")
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "active")

        # 2. Existing revoked link blocks claim (409) without burning invitation
        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_active])
            mock_db.parent_links = AtomicMockCollection([
                {"id": "lnk-rev", "parentId": "parent-A", "studentId": "student-A", "status": "revoked"}
            ])
            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.parent_a, code, "mother")
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertEqual(mock_db.parent_invitations.docs[0]["status"], "active")

        # 3. Inactive (revoked) invitation rejected (400)
        inv_revoked = {**inv_active, "status": "revoked"}
        with patch("services.parent.parent_service.db") as mock_db:
            mock_db.parent_invitations = AtomicMockCollection([inv_revoked])
            with self.assertRaises(Exception) as ctx:
                await claim_invitation_code(self.parent_a, code, "mother")
            self.assertEqual(ctx.exception.status_code, 400)

    async def test_speech_analysis_service_binds_session_and_learner(self):
        speech_col = AtomicMockCollection([
            {"analysisId": "an-a", "sessionId": "sess-shared", "learnerId": "student-A"},
        ])
        with patch("services.learning.speech_analysis.db") as mock_svc_db:
            mock_svc_db.speech_reading_analyses = speech_col
            own = await get_speech_analysis_for_session(session_id="sess-shared", learner_id="student-A")
            other = await get_speech_analysis_for_session(session_id="sess-shared", learner_id="student-B")
            self.assertIsNotNone(own)
            self.assertEqual(own["analysisId"], "an-a")
            self.assertIsNone(other)


if __name__ == "__main__":
    unittest.main()
