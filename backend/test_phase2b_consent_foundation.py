"""
backend/test_phase2b_consent_foundation.py — Phase 2B DPDP Parental Consent Foundation Suite.

Covers:
A. Purpose registry & Pydantic model validation (mass-assignment protection, invalid purposes/states)
B. Database index initialization (idempotent, non-destructive, unique & partial-unique constraints)
C. Consent creation, retrieval, ownership validation, and active-validity checks
D. Controlled state transitions (grant, deny, withdraw, expire) & immutable history preservation
E. Authorization isolation (student, linked parent, unrelated parent, classroom teacher, other teacher, disabled/unauth)
F. Anti-self-verification guard on `mark_consent_record_verified`
G. Audit trail immutability & PII minimization (no emails, names, or token hashes leaked)
H. Parent-link separation (`parent_links` NEVER implies consent or verified legal guardianship)
"""
import copy
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

import database.database as db_module
from database.database import init_consent_indexes
from models.v2_consent import (
    CONSENT_PURPOSE_REGISTRY,
    CURRENT_CONSENT_VERSION,
    CURRENT_POLICY_VERSION,
    ConsentEvidenceRef,
    get_purpose_definition,
    list_consent_purposes,
)
from services.consent import (
    create_pending_consent_request,
    get_consent_audit_trail,
    get_parent_consent_history,
    get_student_consent_records,
    is_consent_active_and_valid,
    mark_consent_record_verified,
    record_consent_decision,
    validate_consent_ownership,
)


class ConsentMockCollection:
    """In-memory async collection honoring basic query ops, sorting, and partial-unique constraints."""

    def __init__(self, docs=None, enforce_active_unique=False):
        self.docs = copy.deepcopy(docs or [])
        self.enforce_active_unique = enforce_active_unique

    def _matches(self, doc, query):
        for k, v in query.items():
            if k == "$or":
                if not any(self._matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                val = doc.get(k)
                if "$in" in v and val not in v["$in"]:
                    return False
                if "$lt" in v and (val is None or val >= v["$lt"]):
                    return False
                if "$gte" in v and (val is None or val < v["$gte"]):
                    return False
            else:
                if doc.get(k) != v:
                    return False
        return True

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if self._matches(doc, query):
                out = copy.deepcopy(doc)
                if projection and projection.get("_id") == 0:
                    out.pop("_id", None)
                return out
        return None

    async def insert_one(self, doc):
        if self.enforce_active_unique and doc.get("status") in ("pending", "granted"):
            for existing in self.docs:
                if (
                    existing.get("status") in ("pending", "granted")
                    and existing.get("studentId") == doc.get("studentId")
                    and existing.get("parentId") == doc.get("parentId")
                    and existing.get("purpose") == doc.get("purpose")
                ):
                    raise DuplicateKeyError("Duplicate active consent record")
        self.docs.append(copy.deepcopy(doc))
        return MagicMock(inserted_id=doc.get("consentId") or doc.get("eventId"))

    async def update_one(self, query, update):
        for doc in self.docs:
            if self._matches(doc, query):
                for sk, sv in (update.get("$set") or {}).items():
                    doc[sk] = copy.deepcopy(sv)
                return MagicMock(matched_count=1, modified_count=1)
        return MagicMock(matched_count=0, modified_count=0)

    def find(self, query, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if self._matches(d, query)]
        if projection and projection.get("_id") == 0:
            for d in matched:
                d.pop("_id", None)

        class _Cursor:
            def __init__(self, items):
                self._items = items

            def sort(self, field, direction=1):
                self._items.sort(key=lambda x: x.get(field) or 0, reverse=(direction < 0))
                return self

            async def to_list(self, length=100):
                return self._items[:length]

        return _Cursor(matched)


class MockConsentDB:
    def __init__(self, users=None, parent_links=None):
        self.users = ConsentMockCollection(users or [])
        self.parent_links = ConsentMockCollection(parent_links or [])
        self.parental_consents = ConsentMockCollection([], enforce_active_unique=True)
        self.consent_audit_logs = ConsentMockCollection([])


class Phase2BConsentFoundationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.student_a = {
            "id": "student-A",
            "name": "Aarav Sharma",
            "email": "aarav@school.org",
            "role": "student",
            "classroomJoined": "CLASS-A",
            "disabled": False,
        }
        self.student_b = {
            "id": "student-B",
            "name": "Rohan Verma",
            "email": "rohan@school.org",
            "role": "student",
            "classroomJoined": "CLASS-B",
            "disabled": False,
        }
        self.parent_a = {
            "id": "parent-A",
            "name": "Meera Sharma",
            "email": "meera@home.org",
            "role": "parent",
            "disabled": False,
        }
        self.parent_b = {
            "id": "parent-B",
            "name": "Unrelated Parent",
            "email": "other@home.org",
            "role": "parent",
            "disabled": False,
        }
        self.teacher_a = {
            "id": "teacher-A",
            "name": "Mrs. Anjali",
            "email": "anjali@school.org",
            "role": "teacher",
            "classroomCode": "CLASS-A",
            "disabled": False,
        }
        self.teacher_b = {
            "id": "teacher-B",
            "name": "Mr. Vikram",
            "email": "vikram@school.org",
            "role": "teacher",
            "classroomCode": "CLASS-B",
            "disabled": False,
        }
        self.disabled_parent = {
            "id": "parent-disabled",
            "name": "Disabled",
            "email": "disabled@home.org",
            "role": "parent",
            "disabled": True,
        }
        self.deleted_student = {
            "id": "student-deleted",
            "name": "Deleted",
            "email": "deleted@school.org",
            "role": "student",
            "deletionState": "pending",
        }
        self.system_actor = {"id": "system-verifier", "role": "system", "disabled": False}

        self.mock_db = MockConsentDB(
            users=[
                self.student_a,
                self.student_b,
                self.parent_a,
                self.parent_b,
                self.teacher_a,
                self.teacher_b,
                self.disabled_parent,
                self.deleted_student,
            ],
            parent_links=[
                {"id": "lnk-a", "parentId": "parent-A", "studentId": "student-A", "status": "active"},
            ],
        )

    # ─── A. Purpose Registry & Schema ─────────────────────────────────────────

    def test_purpose_registry_contains_audit_purposes_and_rejects_unknown(self):
        expected = {
            "coreLearningAccount",
            "dyslexiaScreeningAndProfiling",
            "adaptiveLearningAndProgress",
            "speechAndReadingAnalysis",
            "thirdPartyAiTutorAndGemini",
            "teacherClassroomSharing",
        }
        self.assertEqual(set(CONSENT_PURPOSE_REGISTRY.keys()), expected)
        self.assertEqual(len(list_consent_purposes()), 6)
        self.assertTrue(get_purpose_definition("thirdPartyAiTutorAndGemini").requiresExternalTransfer)
        self.assertFalse(get_purpose_definition("adaptiveLearningAndProgress").requiresExternalTransfer)
        self.assertIsNone(get_purpose_definition("unknownPurpose"))
        self.assertIsNone(get_purpose_definition(""))

    # ─── B. Database Index Initialization ─────────────────────────────────────

    async def test_init_consent_indexes_creates_required_indexes_idempotently(self):
        fake_db = MagicMock()
        fake_db.parental_consents.create_index = AsyncMock()
        fake_db.consent_audit_logs.create_index = AsyncMock()
        fake_db.consent_verification_challenges.create_index = AsyncMock()
        fake_db.consent_verification_challenges.index_information = AsyncMock(return_value={})
        fake_db.consent_verification_challenges.drop_index = AsyncMock()

        await init_consent_indexes(fake_db)

        pc_calls = {c.kwargs.get("name"): c for c in fake_db.parental_consents.create_index.await_args_list}
        al_calls = {c.kwargs.get("name"): c for c in fake_db.consent_audit_logs.create_index.await_args_list}
        ch_calls = fake_db.consent_verification_challenges.create_index.await_args_list

        self.assertIn("uniq_consent_id", pc_calls)
        self.assertTrue(pc_calls["uniq_consent_id"].kwargs["unique"])
        self.assertIn("uniq_active_student_parent_purpose", pc_calls)
        self.assertTrue(pc_calls["uniq_active_student_parent_purpose"].kwargs["unique"])
        self.assertEqual(
            pc_calls["uniq_active_student_parent_purpose"].kwargs["partialFilterExpression"],
            {"status": {"$in": ["pending", "granted"]}},
        )
        # Ensure consent records are NOT configured with TTL deletion
        for call in pc_calls.values():
            self.assertNotIn("expireAfterSeconds", call.kwargs)

        self.assertIn("uniq_consent_event_id", al_calls)
        self.assertIn("idx_audit_consent_ts_desc", al_calls)
        self.assertIn("idx_audit_student_ts_desc", al_calls)
        # Transient verification challenges DO have a TTL index on expiresAt
        self.assertTrue(any(c.kwargs.get("expireAfterSeconds") == 0 for c in ch_calls))

    async def test_init_consent_indexes_propagates_conflict_instead_of_swallowing(self):
        fake_db = MagicMock()
        fake_db.parental_consents.create_index = AsyncMock(side_effect=DuplicateKeyError("conflict"))
        fake_db.consent_audit_logs.create_index = AsyncMock()
        with self.assertRaises(DuplicateKeyError):
            await init_consent_indexes(fake_db)

    # ─── C. Creation, Duplicate Prevention & Parent-Link Separation ───────────

    async def test_parent_link_does_not_imply_consent_or_legal_guardianship(self):
        with patch.object(db_module, "db", self.mock_db):
            # Parent A has active parent_links to Student A, yet NO consent exists
            check = await is_consent_active_and_valid("student-A", "thirdPartyAiTutorAndGemini")
            self.assertFalse(check.valid)
            self.assertIsNone(check.status)
            self.assertFalse(check.legalGuardianVerified)

    async def test_create_pending_consent_grant_withdraw_and_preserve_history(self):
        with patch.object(db_module, "db", self.mock_db):
            # 1. Student creates pending request for external AI tutor
            pending = await create_pending_consent_request(
                self.student_a,
                {
                    "studentId": "student-A",
                    "parentId": "parent-A",
                    "purpose": "thirdPartyAiTutorAndGemini",
                    "relationship": "mother",
                    "collectionMethod": "student_request",
                    "noticeLanguage": "en",
                },
            )
            self.assertEqual(pending.status, "pending")
            self.assertEqual(pending.recordVersion, 1)
            self.assertEqual(pending.consentVersion, CURRENT_CONSENT_VERSION)
            self.assertEqual(pending.policyVersion, CURRENT_POLICY_VERSION)
            self.assertFalse(pending.legalGuardianVerified)
            self.assertIsNone(pending.consentedAt)

            # Duplicate pending request for same (student, parent, purpose) blocked (409)
            with self.assertRaises(HTTPException) as dup_ctx:
                await create_pending_consent_request(
                    self.student_a,
                    {
                        "studentId": "student-A",
                        "parentId": "parent-A",
                        "purpose": "thirdPartyAiTutorAndGemini",
                    },
                )
            self.assertEqual(dup_ctx.exception.status_code, 409)

            # Different purpose IS allowed concurrently
            screening_req = await create_pending_consent_request(
                self.student_a,
                {
                    "studentId": "student-A",
                    "parentId": "parent-A",
                    "purpose": "dyslexiaScreeningAndProfiling",
                },
            )
            self.assertEqual(screening_req.status, "pending")

            # 2. Grant requires explicit declarationAccepted=True
            with self.assertRaises(HTTPException) as decl_ctx:
                await record_consent_decision(
                    self.parent_a,
                    pending.consentId,
                    {"decision": "granted", "declarationAccepted": False},
                )
            self.assertEqual(decl_ctx.exception.status_code, 400)

            # Parent grants AI tutor consent
            granted = await record_consent_decision(
                self.parent_a,
                pending.consentId,
                {
                    "decision": "granted",
                    "declarationAccepted": True,
                    "declarationTextHash": "sha256-notice-v1",
                    "evidenceRef": {"provider": "email_otp", "tokenHash": "secret-hash-xyz"},
                },
            )
            self.assertEqual(granted.status, "granted")
            self.assertIsNotNone(granted.consentedAt)
            # Token hash must NOT leak in public view
            self.assertIsNotNone(granted.evidence)
            self.assertFalse(hasattr(granted.evidence, "tokenHash"))
            # Basic parent_link never implies legalGuardianVerified
            self.assertFalse(granted.legalGuardianVerified)

            # Purpose-specific lookup: AI tutor is valid; screening is still pending (invalid)
            ai_check = await is_consent_active_and_valid("student-A", "thirdPartyAiTutorAndGemini")
            self.assertTrue(ai_check.valid)
            self.assertEqual(ai_check.consentId, pending.consentId)
            scr_check = await is_consent_active_and_valid("student-A", "dyslexiaScreeningAndProfiling")
            self.assertFalse(scr_check.valid)
            self.assertEqual(scr_check.status, "pending")

            # Invalid transition: granted -> denied rejected (409)
            with self.assertRaises(HTTPException) as inv_ctx:
                await record_consent_decision(self.parent_a, pending.consentId, {"decision": "denied"})
            self.assertEqual(inv_ctx.exception.status_code, 409)

            # 3. Parent withdraws AI tutor consent
            withdrawn = await record_consent_decision(
                self.parent_a,
                pending.consentId,
                {"decision": "withdrawn", "reason": "Parent paused external AI"},
            )
            self.assertEqual(withdrawn.status, "withdrawn")
            self.assertIsNotNone(withdrawn.withdrawnAt)

            # Terminal state: withdrawn -> granted rejected (409)
            with self.assertRaises(HTTPException) as term_ctx:
                await record_consent_decision(
                    self.parent_a,
                    pending.consentId,
                    {"decision": "granted", "declarationAccepted": True},
                )
            self.assertEqual(term_ctx.exception.status_code, 409)

            # After withdrawal, check returns invalid
            after_withdraw = await is_consent_active_and_valid("student-A", "thirdPartyAiTutorAndGemini")
            self.assertFalse(after_withdraw.valid)
            self.assertEqual(after_withdraw.status, "withdrawn")

            # 4. Re-request creates NEW v2 record linking previousConsentId (never overwrites v1!)
            v2 = await create_pending_consent_request(
                self.student_a,
                {
                    "studentId": "student-A",
                    "parentId": "parent-A",
                    "purpose": "thirdPartyAiTutorAndGemini",
                },
            )
            self.assertEqual(v2.recordVersion, 2)
            self.assertEqual(v2.previousConsentId, pending.consentId)
            self.assertNotEqual(v2.consentId, pending.consentId)

            # Verify full history & audit trail preserved (zero raw email/name/tokenHash in audit)
            history = await get_parent_consent_history(self.parent_a, student_id="student-A", purpose="thirdPartyAiTutorAndGemini")
            self.assertEqual(len(history), 2)
            events = await get_consent_audit_trail(db_conn=self.mock_db, consent_id=pending.consentId)
            event_types = {e.eventType for e in events}
            self.assertEqual(
                event_types,
                {"CONSENT_REQUEST_CREATED", "CONSENT_GRANTED", "CONSENT_WITHDRAWN"},
            )
            for e in events:
                raw = str(e.model_dump())
                self.assertNotIn("aarav@school.org", raw)
                self.assertNotIn("meera@home.org", raw)
                self.assertNotIn("secret-hash-xyz", raw)

    # ─── D. Denied & Expired Handling ─────────────────────────────────────────

    async def test_denied_and_expired_consent_transitions(self):
        with patch.object(db_module, "db", self.mock_db):
            rec = await create_pending_consent_request(
                self.student_a,
                {"studentId": "student-A", "parentId": "parent-A", "purpose": "speechAndReadingAnalysis"},
            )
            denied = await record_consent_decision(
                self.parent_a,
                rec.consentId,
                {"decision": "denied", "reason": "Declined by guardian"},
            )
            self.assertEqual(denied.status, "denied")
            self.assertIsNotNone(denied.deniedAt)

            # Cannot re-grant a denied record
            with self.assertRaises(HTTPException) as ctx:
                await record_consent_decision(
                    self.parent_a,
                    rec.consentId,
                    {"decision": "granted", "declarationAccepted": True},
                )
            self.assertEqual(ctx.exception.status_code, 409)

            # Expired pending record lazily transitions and audits CONSENT_EXPIRED
            exp_rec = await create_pending_consent_request(
                self.student_a,
                {"studentId": "student-A", "parentId": "parent-A", "purpose": "coreLearningAccount", "expiresInSeconds": 60},
            )
            # Force expiresAt into the past directly in mock storage
            self.mock_db.parental_consents.docs[-1]["expiresAt"] = int(time.time()) - 5

            check = await is_consent_active_and_valid("student-A", "coreLearningAccount")
            self.assertFalse(check.valid)
            self.assertEqual(check.status, "expired")

            exp_events = await get_consent_audit_trail(db_conn=self.mock_db, consent_id=exp_rec.consentId)
            self.assertIn("CONSENT_EXPIRED", {e.eventType for e in exp_events})

    # ─── E. Authorization, Cross-Tenant Isolation & Security ──────────────────

    async def test_authorization_and_cross_tenant_protections(self):
        with patch.object(db_module, "db", self.mock_db):
            # Unauthenticated -> 401
            with self.assertRaises(HTTPException) as unauth:
                await create_pending_consent_request(
                    None,
                    {"studentId": "student-A", "parentId": "parent-A", "purpose": "coreLearningAccount"},
                )
            self.assertEqual(unauth.exception.status_code, 401)

            # Disabled parent / pending-deletion student -> 403
            with self.assertRaises(HTTPException) as dis_ctx:
                await get_parent_consent_history(self.disabled_parent)
            self.assertEqual(dis_ctx.exception.status_code, 403)
            with self.assertRaises(HTTPException) as del_ctx:
                await get_student_consent_records(self.deleted_student, "student-deleted")
            self.assertEqual(del_ctx.exception.status_code, 403)

            # Create valid record for Student A / Parent A
            rec = await create_pending_consent_request(
                self.student_a,
                {"studentId": "student-A", "parentId": "parent-A", "purpose": "teacherClassroomSharing"},
            )

            # Student cannot grant/deny/withdraw own consent -> 403
            with self.assertRaises(HTTPException) as s_grant:
                await record_consent_decision(
                    self.student_a,
                    rec.consentId,
                    {"decision": "granted", "declarationAccepted": True},
                )
            self.assertEqual(s_grant.exception.status_code, 403)

            # Unrelated Parent B cannot read or modify Student A's consent -> 403
            with self.assertRaises(HTTPException) as p_read:
                await get_student_consent_records(self.parent_b, "student-A")
            self.assertEqual(p_read.exception.status_code, 403)
            with self.assertRaises(HTTPException) as p_mod:
                await record_consent_decision(
                    self.parent_b,
                    rec.consentId,
                    {"decision": "granted", "declarationAccepted": True},
                )
            self.assertEqual(p_mod.exception.status_code, 403)
            with self.assertRaises(HTTPException) as p_own:
                await validate_consent_ownership(self.parent_b, rec.consentId)
            self.assertEqual(p_own.exception.status_code, 403)

            # Student B cannot view Student A's consent -> 403
            with self.assertRaises(HTTPException) as s_cross:
                await get_student_consent_records(self.student_b, "student-A")
            self.assertEqual(s_cross.exception.status_code, 403)

            # Teacher A (enrolled classroom) CAN read, CANNOT grant; Teacher B (other classroom) CANNOT read
            teacher_views = await get_student_consent_records(self.teacher_a, "student-A")
            self.assertEqual(len(teacher_views), 1)
            with self.assertRaises(HTTPException) as t_grant:
                await record_consent_decision(
                    self.teacher_a,
                    rec.consentId,
                    {"decision": "granted", "declarationAccepted": True},
                )
            self.assertEqual(t_grant.exception.status_code, 403)
            with self.assertRaises(HTTPException) as t_cross:
                await get_student_consent_records(self.teacher_b, "student-A")
            self.assertEqual(t_cross.exception.status_code, 403)

            # Self-consent attempt (studentId == parentId) -> 403
            with self.assertRaises(HTTPException) as self_ctx:
                await create_pending_consent_request(
                    self.student_a,
                    {"studentId": "student-A", "parentId": "student-A", "purpose": "coreLearningAccount"},
                )
            self.assertEqual(self_ctx.exception.status_code, 403)

    # ─── F. Mass Assignment & Invalid Input ───────────────────────────────────

    async def test_mass_assignment_and_invalid_purpose_rejected(self):
        with patch.object(db_module, "db", self.mock_db):
            # Mass assignment: trying to inject status='granted' or legalGuardianVerified=True
            with self.assertRaises(HTTPException) as ma_ctx:
                await create_pending_consent_request(
                    self.student_a,
                    {
                        "studentId": "student-A",
                        "parentId": "parent-A",
                        "purpose": "coreLearningAccount",
                        "status": "granted",
                        "legalGuardianVerified": True,
                    },
                )
            self.assertEqual(ma_ctx.exception.status_code, 400)

            # Unknown purpose rejected -> 400
            with self.assertRaises(HTTPException) as bad_p:
                await create_pending_consent_request(
                    self.student_a,
                    {
                        "studentId": "student-A",
                        "parentId": "parent-A",
                        "purpose": "marketingAds",
                    },
                )
            self.assertEqual(bad_p.exception.status_code, 400)

            # Invalid decision mass assignment rejected -> 400
            rec = await create_pending_consent_request(
                self.student_a,
                {"studentId": "student-A", "parentId": "parent-A", "purpose": "coreLearningAccount"},
            )
            with self.assertRaises(HTTPException) as bad_dec:
                await record_consent_decision(
                    self.parent_a,
                    rec.consentId,
                    {"decision": "granted", "declarationAccepted": True, "verificationLevel": "id_verified"},
                )
            self.assertEqual(bad_dec.exception.status_code, 400)

    # ─── G. Controlled Verification Hook ──────────────────────────────────────

    async def test_mark_consent_record_verified_blocks_self_verification(self):
        with patch.object(db_module, "db", self.mock_db):
            rec = await create_pending_consent_request(
                self.student_a,
                {"studentId": "student-A", "parentId": "parent-A", "purpose": "coreLearningAccount"},
            )

            # Student and parent CANNOT self-verify
            for caller in (self.student_a, self.parent_a):
                with self.assertRaises(HTTPException) as ctx:
                    await mark_consent_record_verified(
                        caller,
                        rec.consentId,
                        verification_level="id_verified",
                        verification_method="digilocker_id_token",
                    )
                self.assertEqual(ctx.exception.status_code, 403)

            # Teacher cannot record id_verified (only school_attested)
            with self.assertRaises(HTTPException) as t_ctx:
                await mark_consent_record_verified(
                    self.teacher_a,
                    rec.consentId,
                    verification_level="id_verified",
                    verification_method="digilocker_id_token",
                )
            self.assertEqual(t_ctx.exception.status_code, 403)

            # System verification callback succeeds and logs CONSENT_RECORD_VERIFIED without granting consent
            verified = await mark_consent_record_verified(
                self.system_actor,
                rec.consentId,
                verification_level="id_verified",
                verification_method="digilocker_id_token",
                evidence_ref=ConsentEvidenceRef(provider="digilocker", attestationRef="opaque-ref-1"),
            )
            self.assertEqual(verified.verificationStatus, "verified")
            self.assertEqual(verified.verificationLevel, "id_verified")
            self.assertTrue(verified.legalGuardianVerified)
            self.assertEqual(verified.status, "pending")  # Does NOT auto-grant consent!

            events = await get_consent_audit_trail(db_conn=self.mock_db, consent_id=rec.consentId)
            self.assertIn("CONSENT_RECORD_VERIFIED", {e.eventType for e in events})


if __name__ == "__main__":
    unittest.main()
