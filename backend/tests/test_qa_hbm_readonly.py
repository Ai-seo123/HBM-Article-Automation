import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR.name, 'test_qa_hbm.db')}"

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from core.database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
import models.employee  # noqa: F401, E402
import models.wordpress_site  # noqa: F401, E402
from models.employee import Employee  # noqa: E402
from models.wordpress_site import WordPressSite  # noqa: E402
from services import qa_hbm_session  # noqa: E402
from services import wordpress as wp_service  # noqa: E402


class TestHbmQaReadOnlyFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(
            os.environ["DATABASE_URL"],
            connect_args={"check_same_thread": False},
        )
        cls.SessionLocal = sessionmaker(bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

        db = cls.SessionLocal()
        emp = Employee(
            full_name="QA Tester",
            email="qa@espial.test",
            password_hash="x",
            role="employee",
            is_active=True,
        )
        db.add(emp)
        db.add(WordPressSite(id=1, name="EspialSolutions", url="https://espialsolutions.com", username="u1", app_password="p1", is_default=True))
        db.add(WordPressSite(id=2, name="HomeBusinessMag", url="https://homebusinessmag.com", username="", app_password="", is_default=False))
        db.commit()
        db.refresh(emp)
        cls.emp_id = emp.id
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        def _override_get_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _auth_patch(self):
        db = self.SessionLocal()
        emp = db.query(Employee).filter(Employee.id == self.emp_id).first()
        db.expunge(emp)
        db.close()
        return emp

    def test_wp_400_rest_forbidden_status_surfaces_as_401_not_500(self):
        req = httpx.Request("GET", "https://homebusinessmag.com/wp-json/wp/v2/posts")
        resp = httpx.Response(
            400,
            request=req,
            json={
                "code": "rest_invalid_param",
                "message": "Invalid parameter(s): status",
                "data": {
                    "status": 400,
                    "params": {"status": "Status is forbidden."},
                    "details": {
                        "status": {
                            "code": "rest_forbidden_status",
                            "message": "Status is forbidden.",
                            "data": {"status": 401},
                        }
                    },
                },
            },
        )
        fake_site = WordPressSite(id=2, name="HomeBusinessMag", url="https://homebusinessmag.com", username="", app_password="")
        with patch("services.site_service.get_site", return_value=fake_site), \
             patch.object(wp_service, "_wp_request", new=AsyncMock(return_value=resp)):
            r = self.client.get("/api/wordpress/sites/2/drafts")
        self.assertEqual(r.status_code, 401)
        self.assertIn("rest_forbidden_status", r.json()["detail"])

    def test_espial_solutions_draft_listing_remains_200_ok(self):
        req = httpx.Request("GET", "https://espialsolutions.com/wp-json/wp/v2/posts")
        resp = httpx.Response(
            200,
            request=req,
            json=[
                {
                    "id": 101,
                    "title": {"raw": "Espial Draft Article"},
                    "slug": "espial-draft-article",
                    "date": "2026-12-24T10:00:00",
                    "modified": "2026-12-24T10:05:00",
                    "link": "https://espialsolutions.com/?p=101",
                    "status": "draft",
                    "author": 1,
                    "featured_media": 0,
                }
            ],
        )
        fake_site = WordPressSite(id=1, name="EspialSolutions", url="https://espialsolutions.com", username="u1", app_password="p1")
        with patch("services.site_service.get_site", return_value=fake_site), \
             patch.object(wp_service, "_wp_request", new=AsyncMock(return_value=resp)):
            r = self.client.get("/api/wordpress/sites/1/drafts")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["drafts"][0]["id"], 101)

    def test_snapshot_validation_rejects_cookies_nonces_and_off_domain_urls(self):
        sess = qa_hbm_session.create_session(self.emp_id, 2, "https://homebusinessmag.com")
        sid = sess["qa_session_id"]

        with self.assertRaises(ValueError):
            qa_hbm_session.create_session(self.emp_id, 1, "https://espialsolutions.com")

        with self.assertRaises(ValueError):
            qa_hbm_session.store_snapshot(sid, {
                "post_id": 225546,
                "cookies": "wordpress_logged_in=secret",
                "post": {"id": 225546, "status": "draft", "title": {"raw": "Hi"}, "content": {"raw": "<p>Text</p>"}},
            })

        with self.assertRaises(ValueError):
            qa_hbm_session.store_snapshot(sid, {
                "post_id": 225546,
                "x_wp_nonce": "nonce_val",
                "post": {"id": 225546, "status": "draft", "title": {"raw": "Hi"}, "content": {"raw": "<p>Text</p>"}},
            })

        with self.assertRaises(ValueError):
            qa_hbm_session.store_snapshot(sid, {
                "post_id": 225546,
                "post": {"id": 225546, "status": "draft", "title": {"raw": "Hi"}, "content": {"raw": "<p>Text</p>"}},
                "media_data": {"id": 1, "source_url": "https://evil.example.com/payload.jpg"},
            })

        with self.assertRaises(ValueError):
            qa_hbm_session.store_snapshot(sid, {
                "post_id": 999999,
                "post": {"id": 225546, "status": "draft", "title": {"raw": "Hi"}, "content": {"raw": "<p>Text</p>"}},
            })

    def test_complete_hbm_readonly_snapshot_audit_zero_wp_writes_and_honest_not_verifiable(self):
        emp = self._auth_patch()
        fake_hbm = WordPressSite(id=2, name="HomeBusinessMag", url="https://homebusinessmag.com", username="", app_password="")

        from api.routes.auth import get_current_employee
        app.dependency_overrides[get_current_employee] = lambda: emp

        with patch("services.site_service.get_site", return_value=fake_hbm):
            cr = self.client.post("/api/qa/hbm-session", json={"site_id": 2})
        self.assertEqual(cr.status_code, 200)
        sdata = cr.json()
        sid = sdata["qa_session_id"]
        tok = sdata["qa_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Submit drafts list via bearer token
        dr = self.client.post(
            f"/api/qa/hbm-session/{sid}/drafts",
            headers=hdr,
            json={"drafts": [{"id": 225546, "title": "Free Video Templates For YouTube", "slug": "free-video-templates", "status": "draft"}]},
        )
        self.assertEqual(dr.status_code, 200)

        # Submit snapshot with intentionally missing author_data, categories, and unverified dup preflight
        sr = self.client.post(
            f"/api/qa/hbm-session/{sid}/snapshot",
            headers=hdr,
            json={
                "post_id": 225546,
                "post": {
                    "id": 225546,
                    "title": {"raw": "Free Video Templates For YouTube"},
                    "content": {"raw": "<h2><strong>Part 1: Overview</strong></h2><p>Body paragraph explaining video templates clearly.</p>"},
                    "excerpt": {"raw": "Concise factual summary covering free video templates across channels, layouts, and licensing rules for creators."},
                    "status": "draft",
                    "slug": "free-video-templates",
                    "author": 5,
                    "featured_media": 901,
                    "categories": [44],
                    "tags": [],
                    "meta": {
                        "_yoast_wpseo_focuskw": "video templates",
                        "_yoast_wpseo_metadesc": "Concise factual summary covering free video templates across channels, layouts, and licensing rules for creators.",
                    },
                },
                "author_data": {},
                "media_data": {},
                "categories": [],
                "duplicate_preflight": {"verified": False, "conflicting_posts": [], "reason": "Skipped in test"},
            },
        )
        self.assertEqual(sr.status_code, 200)

        # Audit via /api/qa/run with cookie auth mock & zero WP HTTP calls
        with patch("services.site_service.get_site", return_value=fake_hbm), \
             patch("api.routes.qa.get_session_and_employee", return_value=(None, emp)), \
             patch.object(wp_service, "_wp_request", side_effect=AssertionError("Must not call WordPress REST for preloaded HBM snapshot")), \
             patch("services.qa_engine._test_link", new=AsyncMock(return_value={"status": "PASS", "code": 200})):
            self.client.cookies.set("espial_session", "sess-cookie-ok")
            ar = self.client.post(
                "/api/qa/run",
                json={"site_id": 2, "post_id": 225546, "qa_session_id": sid, "docx_source": {"type": "none"}},
            )
        self.assertEqual(ar.status_code, 200)
        res = ar.json()
        self.assertTrue(res["zero_write_guarantee"])
        self.assertEqual(len(res["categories"]), 10)

        # Missing metadata MUST report NOT VERIFIABLE (not PASS)
        cat_checks = {c["key"]: c["status"] for c in res["categories"]["categories_and_tags"]}
        auth_checks = {c["key"]: c["status"] for c in res["categories"]["author"]}
        img_checks = {c["key"]: c["status"] for c in res["categories"]["images"]}
        dup_checks = {c["key"]: c["status"] for c in res["categories"]["duplicate_check"]}

        self.assertEqual(cat_checks["primary_category"], "NOT VERIFIABLE")
        self.assertEqual(auth_checks["prohibited_author_check"], "NOT VERIFIABLE")
        self.assertEqual(img_checks["alt_text_describes_image"], "NOT VERIFIABLE")
        self.assertEqual(dup_checks["duplicate_post_check"], "NOT VERIFIABLE")


if __name__ == "__main__":
    unittest.main()
