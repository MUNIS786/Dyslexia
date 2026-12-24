"""
backend/test_phase2c_guardian_verification.py — Phase 2C Guardian Verification & Consent Collection Suite.

Covers:
1. Authentication & Authorization (401 unauth, 403 disabled/pending-deletion, cross-family,
   student verifying self, teacher attempting legal guardian verification, self-consent).
2. Email OTP Verification Security (CSPRNG challenge, valid confirm, wrong OTP, expiry,
   replay, max-attempt lockout, resend cooldown, concurrent single-use, context mismatch,
   honest delivery failure handling, legalGuardianVerified remains False).
3. Teacher School Attestation (distinct from legal guardianship, classroom-scoped, never grants).
4. Consent Collection APIs (requests, pending, history, students, detail, decision, audit,
   duplicate decisions, invalid transitions, unknown purposes, mass assignment, concurrent decisions).
5. Audit Trail & Log Redaction (no OTPs, hashes, tokens, or emails leaked).
"""
import asyncio
import copy
import logging
import re
import time
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

import database.database as db_module
from main import app
from core.config import settings
from core.logging_config import RedactingFilter
from deps.deps import get_current_user, make_token
from services.auth_rate_limiter import AuthRateLimiter
from services.consent import (
    confirm_email_otp_challenge,
    record_consent_decision,
)
from services.email_service import (
    clear_dispatched_emails,
    get_dispatched_emails,
)


class Phase2CMockCollection:
    """In-memory async collection supporting $inc, $set, $or, BSON Date vs int bracketing, and unique enforcement."""

    def __init__(self, docs=None, active_consent_unique=False):
        self.docs = copy.deepcopy(docs or [])
        self.active_consent_unique = active_consent_unique

    def _matches(self, doc, query):
        for k, v in query.items():
            if k == "$or":
                if not any(self._matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                val = doc.get(k)
                if "$in" in v and val not in v["$in"]:
                    return False
                if "$lt" in v:
                    t = v["$lt"]
                    if val is None or isinstance(val, datetime) != isinstance(t, datetime) or val >= t:
                        return False
                if "$gte" in v:
                    t = v["$gte"]
                    if val is None or isinstance(val, datetime) != isinstance(t, datetime) or val < t:
                        return False
            else:
                if doc.get(k) != v:
                    return False
        return True

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if self._matches(doc, query):
                out = copy.deepcopy(doc)
                if projection:
                    for pk, pv in projection.items():
                        if pv == 0:
                            out.pop(pk, None)
                return out
        return None

    async def insert_one(self, doc):
        if self.active_consent_unique and doc.get("status") in ("pending", "granted"):
            for ex in self.docs:
                if (
                    ex.get("status") in ("pending", "granted")
                    and ex.get("studentId") == doc.get("studentId")
                    and ex.get("parentId") == doc.get("parentId")
                    and ex.get("purpose") == doc.get("purpose")
                ):
                    raise DuplicateKeyError("duplicate active consent")
        self.docs.append(copy.deepcopy(doc))
        return MagicMock(inserted_id=doc.get("challengeId") or doc.get("consentId") or doc.get("eventId"))

    async def update_one(self, query, update):
        for doc in self.docs:
            if self._matches(doc, query):
                for ik, iv in (update.get("$inc") or {}).items():
                    doc[ik] = int(doc.get(ik, 0)) + iv
                for sk, sv in (update.get("$set") or {}).items():
                    doc[sk] = copy.deepcopy(sv)
                return MagicMock(matched_count=1, modified_count=1)
        return MagicMock(matched_count=0, modified_count=0)

    async def update_many(self, query, update):
        count = 0
        for doc in self.docs:
            if self._matches(doc, query):
                for sk, sv in (update.get("$set") or {}).items():
                    doc[sk] = copy.deepcopy(sv)
                count += 1
        return MagicMock(matched_count=count, modified_count=count)

    def find(self, query, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if self._matches(d, query)]
        if projection:
            for d in matched:
                for pk, pv in projection.items():
                    if pv == 0:
                        d.pop(pk, None)

        class _Cursor:
            def __init__(self, items):
                self._items = items

            def sort(self, field, direction=1):
                self._items.sort(key=lambda x: x.get(field) or 0, reverse=(direction < 0))
                return self

            async def to_list(self, length=100):
                return self._items[:length]

        return _Cursor(matched)


class MockPhase2CDB:
    def __init__(self, users, parent_links):
        self.users = Phase2CMockCollection(users)
        self.parent_links = Phase2CMockCollection(parent_links)
        self.parental_consents = Phase2CMockCollection([], active_consent_unique=True)
        self.consent_audit_logs = Phase2CMockCollection([])
        self.consent_verification_challenges = Phase2CMockCollection([])


class Phase2CGuardianVerificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        AuthRateLimiter.reset()
        AuthRateLimiter.set_enabled(False)
        clear_dispatched_emails()
        app.dependency_overrides.clear()

        self.student_a = {
            "id": "student-A",
            "name": "Aarav Sharma",
            "email": "aarav@school.org",
            "role": "student",
            "classroomJoined": "CLASS-A",
            "disabled": False,
            "token_version": 1,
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
        self.teacher_a = {
            "id": "teacher-A",
            "name": "Mrs. Anjali",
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
        self.disabled_parent = {
            "id": "parent-disabled",
            "name": "Disabled Parent",
            "email": "disabled@home.org",
            "role": "parent",
            "disabled": True,
            "token_version": 1,
        }
        self.deleting_parent = {
            "id": "parent-deleting",
            "name": "Deleting Parent",
            "email": "deleting@home.org",
            "role": "parent",
            "disabled": False,
            "deletionState": "pending",
            "token_version": 1,
        }

        self.mock_db = MockPhase2CDB(
            users=[
                self.student_a, self.student_b,
                self.parent_a, self.parent_b,
                self.teacher_a, self.teacher_b,
                self.disabled_parent, self.deleting_parent,
            ],
            parent_links=[
                {"id": "lnk-a", "parentId": "parent-A", "studentId": "student-A", "status": "active"},
            ],
        )

    def tearDown(self):
        app.dependency_overrides.clear()
        clear_dispatched_emails()
        AuthRateLimiter.reset()

    def _extract_last_otp(self) -> str:
        emails = [e for e in get_dispatched_emails() if e.get("category") == "guardian_otp"]
        self.assertTrue(emails, "Expected guardian_otp email in dev mailbox")
        m = re.search(r"one-time verification code is:\s*(\d{6})", emails[-1]["text"])
        self.assertIsNotNone(m, "Could not parse 6-digit OTP from email text")
        return m.group(1)

    def _create_sample_consent(self, student_id="student-A", parent_id="parent-A", purpose="thirdPartyAiTutorAndGemini") -> dict:
        app.dependency_overrides[get_current_user] = lambda: self.student_a if student_id == "student-A" else self.student_b
        res = self.client.post(
            "/api/v2/consent/requests",
            json={"studentId": student_id, "parentId": parent_id, "purpose": purpose},
        )
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    # ─── 1. Auth & Authorization ──────────────────────────────────────────────

    def test_auth_and_account_state_guards(self):
        # Unauthenticated calls -> 401
        self.assertEqual(self.client.get("/api/v2/consent/purposes").status_code, 401)
        self.assertEqual(self.client.get("/api/v2/consent/parent/pending").status_code, 401)
        self.assertEqual(self.client.post("/api/v2/consent/requests", json={}).status_code, 401)

        with patch.object(db_module, "db", self.mock_db), \
             patch("database.database.db", self.mock_db):
            # Real JWT checks for disabled & pending-deletion accounts -> 403
            dis_tok = make_token(self.disabled_parent["id"], token_version=1)
            del_tok = make_token(self.deleting_parent["id"], token_version=1)
            self.assertEqual(
                self.client.get("/api/v2/consent/parent/pending", headers={"Authorization": f"Bearer {dis_tok}"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.get("/api/v2/consent/parent/pending", headers={"Authorization": f"Bearer {del_tok}"}).status_code,
                403,
            )

    def test_cross_family_self_verification_and_role_isolation(self):
        with patch.object(db_module, "db", self.mock_db), \
             patch.object(settings, "EMAIL_PROVIDER", "console"):
            created = self._create_sample_consent()
            cid = created["consent"]["consentId"]

            # Student cannot start/confirm verification or decide consent -> 403
            app.dependency_overrides[get_current_user] = lambda: self.student_a
            self.assertEqual(self.client.post(f"/api/v2/consent/{cid}/verification/start").status_code, 403)
            self.assertEqual(
                self.client.post(f"/api/v2/consent/{cid}/verification/confirm", json={"challengeId": "x", "otp": "123456"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(f"/api/v2/consent/{cid}/decision", json={"decision": "granted", "declarationAccepted": True}).status_code,
                403,
            )

            # Unrelated Parent B cannot read, verify, or decide Student A's consent -> 403
            app.dependency_overrides[get_current_user] = lambda: self.parent_b
            self.assertEqual(self.client.get(f"/api/v2/consent/{cid}").status_code, 403)
            self.assertEqual(self.client.post(f"/api/v2/consent/{cid}/verification/start").status_code, 403)
            self.assertEqual(self.client.get(f"/api/v2/consent/{cid}/audit").status_code, 403)
            self.assertEqual(
                self.client.post(f"/api/v2/consent/{cid}/decision", json={"decision": "granted", "declarationAccepted": True}).status_code,
                403,
            )

            # Teacher cannot initiate OTP verification or grant consent -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a
            self.assertEqual(self.client.post(f"/api/v2/consent/{cid}/verification/start").status_code, 403)
            self.assertEqual(
                self.client.post(f"/api/v2/consent/{cid}/decision", json={"decision": "granted", "declarationAccepted": True}).status_code,
                403,
            )

            # Self-consent creation rejected -> 403
            app.dependency_overrides[get_current_user] = lambda: self.student_a
            self.assertEqual(
                self.client.post(
                    "/api/v2/consent/requests",
                    json={"studentId": "student-A", "parentId": "student-A", "purpose": "coreLearningAccount"},
                ).status_code,
                403,
            )

    # ─── 2. Email OTP Verification Security ───────────────────────────────────

    async def test_email_otp_valid_flow_replay_cooldown_and_no_leakage(self):
        with patch.object(db_module, "db", self.mock_db), \
             patch.object(settings, "EMAIL_PROVIDER", "console"):
            created = self._create_sample_consent()
            cid = created["consent"]["consentId"]
            # Honest console delivery status reported
            self.assertEqual(created["deliveryStatus"], "recorded_console")

            # Start OTP as Parent A
            app.dependency_overrides[get_current_user] = lambda: self.parent_a
            start_res = self.client.post(f"/api/v2/consent/{cid}/verification/start")
            self.assertEqual(start_res.status_code, 200, start_res.text)
            start_data = start_res.json()
            self.assertEqual(start_data["deliveryStatus"], "recorded_console")
            self.assertFalse(start_data["legalGuardianVerified"])
            # Response MUST NOT leak OTP or hash
            self.assertNotIn("otp", start_data)
            self.assertNotIn("otpHash", start_data)

            otp = self._extract_last_otp()
            ch_id = start_data["challengeId"]

            # Stored challenge hashes OTP (raw OTP not stored in DB)
            stored_ch = self.mock_db.consent_verification_challenges.docs[0]
            self.assertNotEqual(stored_ch["otpHash"], otp)
            self.assertIsInstance(stored_ch["expiresAt"], datetime)
            self.assertEqual(stored_ch["expiresAt"].tzinfo, timezone.utc)

            # Resend cooldown blocks immediate second request -> 429
            cooldown_res = self.client.post(f"/api/v2/consent/{cid}/verification/start")
            self.assertEqual(cooldown_res.status_code, 429)

            # Concurrent consumption of same valid OTP: exactly 1 succeeds, 1 fails
            results = await asyncio.gather(
                confirm_email_otp_challenge(self.parent_a, cid, ch_id, otp),
                confirm_email_otp_challenge(self.parent_a, cid, ch_id, otp),
                return_exceptions=True,
            )
            ok = [r for r in results if not isinstance(r, Exception)]
            err = [r for r in results if isinstance(r, Exception)]
            self.assertEqual(len(ok), 1)
            self.assertEqual(len(err), 1)
            self.assertEqual(ok[0].verificationLevel, "email_verified")
            # Email OTP confirms mailbox control ONLY — NOT legal guardianship!
            self.assertFalse(ok[0].legalGuardianVerified)
            # Verification does NOT auto-grant consent
            self.assertEqual(ok[0].consentStatus, "pending")

            # Replayed OTP fails -> 400
            replay_res = self.client.post(
                f"/api/v2/consent/{cid}/verification/confirm",
                json={"challengeId": ch_id, "otp": otp},
            )
            self.assertEqual(replay_res.status_code, 400)

            # Audit events contain ZERO raw OTP, otpHash, or email addresses
            audit_res = self.client.get(f"/api/v2/consent/{cid}/audit")
            self.assertEqual(audit_res.status_code, 200)
            audit_blob = str(audit_res.json())
            event_types = {e["eventType"] for e in audit_res.json()}
            self.assertIn("CONSENT_REQUEST_CREATED", event_types)
            self.assertIn("CONSENT_REQUEST_DELIVERY_REPORTED", event_types)
            self.assertIn("VERIFICATION_CHALLENGE_CREATED", event_types)
            self.assertIn("CONSENT_RECORD_VERIFIED", event_types)
            self.assertIn("VERIFICATION_SUCCEEDED", event_types)
            self.assertNotIn(otp, audit_blob)
            self.assertNotIn(stored_ch["otpHash"], audit_blob)
            self.assertNotIn("meera@home.org", audit_blob)
            self.assertNotIn("aarav@school.org", audit_blob)

    def test_email_otp_wrong_attempts_lockout_expiry_and_context_mismatch(self):
        with patch.object(db_module, "db", self.mock_db), \
             patch.object(settings, "EMAIL_PROVIDER", "console"):
            c1 = self._create_sample_consent(purpose="coreLearningAccount")["consent"]["consentId"]
            c2 = self._create_sample_consent(purpose="speechAndReadingAnalysis")["consent"]["consentId"]

            app.dependency_overrides[get_current_user] = lambda: self.parent_a
            s1 = self.client.post(f"/api/v2/consent/{c1}/verification/start").json()
            ch1 = s1["challengeId"]
            otp1 = self._extract_last_otp()

            # Context mismatch: challenge for c1 CANNOT confirm c2 -> 403
            mismatch = self.client.post(
                f"/api/v2/consent/{c2}/verification/confirm",
                json={"challengeId": ch1, "otp": otp1},
            )
            self.assertEqual(mismatch.status_code, 403)

            # Wrong OTP attempts (4 x 400, 5th -> 429 locked)
            wrong = "000000" if otp1 != "000000" else "999999"
            for i in range(4):
                r = self.client.post(f"/api/v2/consent/{c1}/verification/confirm", json={"challengeId": ch1, "otp": wrong})
                self.assertEqual(r.status_code, 400, f"attempt {i+1}")
            lock_res = self.client.post(f"/api/v2/consent/{c1}/verification/confirm", json={"challengeId": ch1, "otp": wrong})
            self.assertEqual(lock_res.status_code, 429)

            # Even correct OTP fails after lockout -> 429
            after_lock = self.client.post(f"/api/v2/consent/{c1}/verification/confirm", json={"challengeId": ch1, "otp": otp1})
            self.assertEqual(after_lock.status_code, 429)

            # Expired challenge rejected -> 400 + VERIFICATION_EXPIRED audited
            s2 = self.client.post(f"/api/v2/consent/{c2}/verification/start").json()
            ch2 = s2["challengeId"]
            otp2 = self._extract_last_otp()
            for d in self.mock_db.consent_verification_challenges.docs:
                if d["challengeId"] == ch2:
                    d["expiresAt"] = datetime.now(timezone.utc) - timedelta(seconds=5)
            exp_res = self.client.post(f"/api/v2/consent/{c2}/verification/confirm", json={"challengeId": ch2, "otp": otp2})
            self.assertEqual(exp_res.status_code, 400)
            audit2 = self.client.get(f"/api/v2/consent/{c2}/audit").json()
            self.assertIn("VERIFICATION_EXPIRED", {e["eventType"] for e in audit2})

    def test_delivery_failure_reported_honestly_and_marks_challenge_failed(self):
        with patch.object(db_module, "db", self.mock_db), \
             patch.object(settings, "EMAIL_PROVIDER", "smtp"), \
             patch.object(settings, "SMTP_HOST", ""):
            created = self._create_sample_consent(purpose="adaptiveLearningAndProgress")
            cid = created["consent"]["consentId"]
            self.assertEqual(created["deliveryStatus"], "failed_not_configured")

            app.dependency_overrides[get_current_user] = lambda: self.parent_a
            res = self.client.post(f"/api/v2/consent/{cid}/verification/start")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data["deliveryStatus"], "failed_not_configured")
            self.assertEqual(self.mock_db.consent_verification_challenges.docs[0]["status"], "delivery_failed")

            audit = self.client.get(f"/api/v2/consent/{cid}/audit").json()
            self.assertIn("VERIFICATION_CHALLENGE_DELIVERY_FAILED", {e["eventType"] for e in audit})

    # ─── 3. School Attestation Distinct from Legal Guardianship ───────────────

    def test_school_attestation_distinct_and_classroom_scoped(self):
        with patch.object(db_module, "db", self.mock_db):
            cid = self._create_sample_consent(purpose="teacherClassroomSharing")["consent"]["consentId"]

            # Wrong classroom teacher rejected -> 403
            app.dependency_overrides[get_current_user] = lambda: self.teacher_b
            self.assertEqual(
                self.client.post(
                    f"/api/v2/consent/{cid}/verification/school-attest",
                    json={"attestationRef": "REG-2026-01"},
                ).status_code,
                403,
            )

            # Classroom teacher A succeeds; legalGuardianVerified MUST remain False; status stays pending
            app.dependency_overrides[get_current_user] = lambda: self.teacher_a
            ok = self.client.post(
                f"/api/v2/consent/{cid}/verification/school-attest",
                json={"attestationRef": "REG-2026-01"},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            body = ok.json()
            self.assertEqual(body["verificationLevel"], "school_attested")
            self.assertFalse(body["legalGuardianVerified"])
            self.assertEqual(body["consentStatus"], "pending")

    # ─── 4. Consent Collection Decisions, Concurrency & Validation ────────────

    async def test_consent_collection_lifecycle_and_concurrent_decisions(self):
        with patch.object(db_module, "db", self.mock_db):
            cid = self._create_sample_consent(purpose="dyslexiaScreeningAndProfiling")["consent"]["consentId"]

            # Parent pending list contains the new request
            app.dependency_overrides[get_current_user] = lambda: self.parent_a
            pending = self.client.get("/api/v2/consent/parent/pending").json()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["consentId"], cid)

            # Mass assignment / unknown purpose rejected -> 422
            self.assertEqual(
                self.client.post(
                    "/api/v2/consent/requests",
                    json={"studentId": "student-A", "parentId": "parent-A", "purpose": "targetedAds"},
                ).status_code,
                422,
            )
            self.assertEqual(
                self.client.post(
                    f"/api/v2/consent/{cid}/decision",
                    json={"decision": "granted", "declarationAccepted": True, "legalGuardianVerified": True},
                ).status_code,
                422,
            )

            # Concurrent grant + deny: exactly 1 succeeds, 1 receives 409
            results = await asyncio.gather(
                record_consent_decision(self.parent_a, cid, {"decision": "granted", "declarationAccepted": True}),
                record_consent_decision(self.parent_a, cid, {"decision": "denied", "reason": "No"}),
                return_exceptions=True,
            )
            ok = [r for r in results if not isinstance(r, Exception)]
            err = [r for r in results if isinstance(r, Exception)]
            self.assertEqual(len(ok), 1)
            self.assertEqual(len(err), 1)
            self.assertEqual(err[0].status_code, 409)

            # Duplicate decision rejected and audited as CONSENT_DECISION_REJECTED
            dup = self.client.post(
                f"/api/v2/consent/{cid}/decision",
                json={"decision": "granted", "declarationAccepted": True},
            )
            self.assertEqual(dup.status_code, 409)
            audit = self.client.get(f"/api/v2/consent/{cid}/audit").json()
            self.assertIn("CONSENT_DECISION_REJECTED", {e["eventType"] for e in audit})

    # ─── 5. Logging Redaction ─────────────────────────────────────────────────

    def test_logging_redacts_otp_values(self):
        filt = RedactingFilter()
        rec_json = logging.LogRecord("t", logging.INFO, "", 0, '{"otp": "482913", "otpHash": "deadbeef"}', None, None)
        filt.filter(rec_json)
        self.assertNotIn("482913", rec_json.msg)
        self.assertNotIn("deadbeef", rec_json.msg)

        rec_qs = logging.LogRecord("t", logging.INFO, "", 0, "confirm?otp=482913&otpCode=654321", None, None)
        filt.filter(rec_qs)
        self.assertNotIn("482913", rec_qs.msg)
        self.assertNotIn("654321", rec_qs.msg)


if __name__ == "__main__":
    unittest.main()
