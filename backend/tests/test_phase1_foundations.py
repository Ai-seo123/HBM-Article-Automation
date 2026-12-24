import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR.name, 'test_phase1.db')}"

from core.database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
import models.employee  # noqa: F401, E402
import models.wp_worker  # noqa: F401, E402
from models.employee import Employee  # noqa: E402
from services import basecamp_parser as bp  # noqa: E402
from services import gemini as gemini_service  # noqa: E402
from services import seo_optimizer  # noqa: E402
from services import wp_worker_service as worker_svc  # noqa: E402


class TestBasecampParserPhase1(unittest.TestCase):
    def test_featured_image_does_not_trigger_featured_category(self):
        html = (
            "<p>Name of category: Lending and Loans</p>"
            "<p>Please upload a relevant featured image with alt text.</p>"
        )
        res = bp.parse_instructions(html)
        self.assertEqual(res["category"]["primary"], "Lending and Loans")
        self.assertFalse(res["category"]["featured"])
        self.assertNotIn("Featured", res["category"]["all"])

    def test_explicit_featured_category_is_detected(self):
        html = (
            "<p>Primary Category: Small Business</p>"
            "<p>Featured Category: Yes</p>"
        )
        res = bp.parse_instructions(html)
        self.assertEqual(res["category"]["primary"], "Small Business")
        self.assertTrue(res["category"]["featured"])
        self.assertIn("Featured", res["category"]["all"])

    def test_categories_list_with_featured_detected(self):
        html = "<p>Categories: Featured, Marketing</p>"
        res = bp.parse_instructions(html)
        self.assertEqual(res["category"]["primary"], "Marketing")
        self.assertTrue(res["category"]["featured"])

    def test_parse_expert_distinct_from_author(self):
        html = (
            "<p>Author: Jane Editor</p>"
            "<p>Expert Name: Dr. Alex Rivera</p>"
            "<p>Expert Credentials: CPA, Small Business Lending Advisor</p>"
            "<p>Please include an author bio box at the end.</p>"
        )
        res = bp.parse_instructions(html)
        self.assertEqual(res["author"], "Jane Editor")
        self.assertEqual(res["expert"]["expert_name"], "Dr. Alex Rivera")
        self.assertEqual(res["expert"]["expert_credentials"], "CPA, Small Business Lending Advisor")
        self.assertTrue(res["expert"]["author_box_requested"])

    def test_parse_expert_never_invents_values(self):
        html = "<p>Category: Tech</p><p>Author: John Doe</p>"
        res = bp.parse_instructions(html)
        self.assertIsNone(res["expert"]["expert_name"])
        self.assertIsNone(res["expert"]["expert_credentials"])
        self.assertFalse(res["expert"]["author_box_requested"])

    def test_parse_tags_explicit_only(self):
        html = "<p>Tags: cash flow, SBA loans, cash flow</p><p>General article prose here.</p>"
        res = bp.parse_instructions(html)
        self.assertEqual(res["tags"], ["cash flow", "SBA loans"])

        html_none = "<p>Tags: None</p>"
        self.assertEqual(bp.parse_instructions(html_none)["tags"], [])

    def test_parse_authority_links_ignores_unrelated_links(self):
        html = (
            '<p>See our doc link: <a href="https://docs.google.com/document/d/abc">Source Doc</a></p>'
            '<p>Authority link: <a href="https://www.entrepreneur.com/growing-a-business/example/123">Guide</a></p>'
        )
        res = bp.parse_instructions(html)
        urls = [l["url"] for l in res["authority_links"]]
        self.assertEqual(urls, ["https://www.entrepreneur.com/growing-a-business/example/123"])
        self.assertNotIn("https://docs.google.com/document/d/abc", urls)

    def test_parse_author_separates_name_and_designation(self):
        html = "<p>AUTHOR: Richard Henderson, Publisher, HBM</p>"
        res = bp.parse_instructions(html)
        self.assertEqual(res["author"], "Richard Henderson")
        self.assertEqual(res["author_designation"], "Publisher, HBM")

    def test_parse_author_shayla_hirsch_exact(self):
        html = "<p><strong>AUTHOR: Shayla Hirsch</strong></p>"
        res = bp.parse_instructions(html)
        self.assertEqual(res["author"], "Shayla Hirsch")
        self.assertIsNone(res["author_designation"])

    def test_parse_author_missing_never_invents_or_uses_prose(self):
        html = (
            "<p>Name of category: Tele-Marketing</p>"
            "<p>Written by someone in prose without explicit AUTHOR field.</p>"
            "<p>If no author link to the Editor account.</p>"
        )
        res = bp.parse_instructions(html)
        self.assertIsNone(res["author"])
        self.assertIsNone(res["author_designation"])

    def test_split_author_and_designation_direct(self):
        self.assertEqual(
            bp.split_author_and_designation("Richard Henderson, Publisher, HBM"),
            ("Richard Henderson", "Publisher, HBM"),
        )
        self.assertEqual(
            bp.split_author_and_designation("Shayla Hirsch"),
            ("Shayla Hirsch", None),
        )


class TestGeminiAndOptimizerPhase1(unittest.TestCase):
    def test_synonyms_never_duplicate_focus_keyphrase(self):
        fake_resp = (
            '{"focus_keyphrase":"small business loans",'
            '"seo_title":"Small Business Loans Guide for Owners",'
            '"meta_description":"Learn how small business loans help growing companies manage cash flow and compare flexible financing options with confidence today.",'
            '"slug":"small-business-loans-guide",'
            '"synonyms":"small business loans, startup financing, Startup Financing",'
            '"excerpt":"Learn how small business loans help growing companies manage cash flow and compare flexible financing options with confidence today."}'
        )
        with patch.object(gemini_service, "_call_gemini", new=AsyncMock(return_value=fake_resp)):
            out = asyncio.run(
                gemini_service.generate_seo(
                    article_title="Small Business Loans Guide for Owners",
                    article_text_plain="Article body text.",
                    client_instructions_html="",
                    parsed_seo={},
                )
            )
        self.assertEqual(out["synonyms"], "startup financing")

    def test_synonyms_empty_when_omitted(self):
        fake_resp = (
            '{"focus_keyphrase":"remote team culture",'
            '"seo_title":"Remote Team Culture Guide",'
            '"meta_description":"Discover practical ways remote team culture improves productivity across distributed teams while building lasting trust every day.",'
            '"slug":"remote-team-culture-guide",'
            '"synonyms":"",'
            '"excerpt":"Discover practical ways remote team culture improves productivity across distributed teams while building lasting trust every day."}'
        )
        with patch.object(gemini_service, "_call_gemini", new=AsyncMock(return_value=fake_resp)):
            out = asyncio.run(
                gemini_service.generate_seo(
                    article_title="Remote Team Culture Guide",
                    article_text_plain="Body.",
                    client_instructions_html="",
                    parsed_seo={},
                )
            )
        self.assertEqual(out["synonyms"], "")

    def test_internal_links_tertiary_fallback_reports_actual_anchor(self):
        html = (
            "<p>This article covers helpful insights and clear resources for planning next year.</p>"
            "<p>Another sentence mentions basic details and practical tips.</p>"
        )
        _, added = seo_optimizer.inject_internal_links(html, focus_keyphrase="unrelated phrase")
        self.assertGreaterEqual(len(added), 1)
        for item in added:
            self.assertIn(f">{item['anchor']}</a>", _)


class TestJobScopedSingleUseTokensPhase1(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp_dir.name, "phase1_worker.db")
        self.engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine)

        def override_get_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

        db = self.SessionLocal()
        emp = Employee(
            email="phase1@espialsolutions.com",
            full_name="Phase One",
            password_hash="hash",
            role="employee",
            is_active=True,
        )
        db.add(emp)
        db.commit()
        db.refresh(emp)
        self.emp_id = emp.id
        db.close()

    def tearDown(self):
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmp_dir.cleanup()

    def test_schema_upgrade_adds_job_id_and_consumed_at(self):
        tmp = tempfile.TemporaryDirectory()
        eng = create_engine(f"sqlite:///{os.path.join(tmp.name, 'legacy.db')}")
        with eng.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE wp_worker_tokens ("
                    "id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL, "
                    "token_hash VARCHAR(64) NOT NULL, expires_at TIMESTAMP NOT NULL, "
                    "revoked_at TIMESTAMP, last_seen_at TIMESTAMP, created_at TIMESTAMP NOT NULL)"
                )
            )
        worker_svc.ensure_wp_worker_schema(eng)
        cols = {c["name"] for c in inspect(eng).get_columns("wp_worker_tokens")}
        self.assertIn("job_id", cols)
        self.assertIn("consumed_at", cols)
        eng.dispose()
        tmp.cleanup()

    def test_handoff_token_bound_to_single_job_and_consumed_on_completion(self):
        db = self.SessionLocal()
        j1 = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p1-j1")
        j2 = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p1-j2")
        j1_id = j1.id
        j2_id = j2.id
        tok1, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=j1_id)
        db.close()

        hdr = {"Authorization": f"Bearer {tok1}"}

        # Cross-job access MUST be rejected (403)
        self.assertEqual(self.client.get(f"/api/wp-worker/jobs/{j2_id}/poll", headers=hdr).status_code, 403)
        self.assertEqual(
            self.client.post(f"/api/wp-worker/jobs/{j2_id}/status", headers=hdr, json={"status": "logged_in"}).status_code,
            403,
        )

        # Same-job poll & completion succeed
        self.assertEqual(self.client.get(f"/api/wp-worker/jobs/{j1_id}/poll", headers=hdr).status_code, 200)
        comp = self.client.post(
            f"/api/wp-worker/jobs/{j1_id}/status",
            headers=hdr,
            json={"status": "completed", "wp_post_id": 225199, "wp_post_status": "draft"},
        )
        self.assertEqual(comp.status_code, 200)
        self.assertEqual(comp.json()["status"], "completed")

        # Token is now consumed — replay MUST fail (401)
        self.assertEqual(self.client.get(f"/api/wp-worker/jobs/{j1_id}/poll", headers=hdr).status_code, 401)
        self.assertEqual(
            self.client.post(
                f"/api/wp-worker/jobs/{j1_id}/status",
                headers=hdr,
                json={"status": "failed", "error_message": "replay"},
            ).status_code,
            401,
        )

    def test_issuing_new_handoff_token_revokes_previous_and_cancel_revokes(self):
        db = self.SessionLocal()
        j = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p1-j3")
        tok_old, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=j.id)
        tok_new, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=j.id)
        self.assertIsNone(worker_svc.authenticate_worker_token(db, tok_old, expected_job_id=j.id))
        self.assertIsNotNone(worker_svc.authenticate_worker_token(db, tok_new, expected_job_id=j.id))

        worker_svc.cancel_job(db, j.id, self.emp_id)
        self.assertIsNone(worker_svc.authenticate_worker_token(db, tok_new, expected_job_id=j.id))
        db.close()

    def test_completed_job_cannot_be_downgraded(self):
        db = self.SessionLocal()
        j = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p1-j4")
        worker_svc.update_job_status(db, j.id, self.emp_id, "completed", wp_post_id=225200, wp_post_status="draft")
        res = worker_svc.update_job_status(db, j.id, self.emp_id, "failed", error_message="stale error")
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.wp_post_id, 225200)
        db.close()

    def test_hbm_logged_in_process_reaches_paused_image_and_preserves_author_designation(self):
        import core.database as core_db
        import services.article_processor as processor
        from schemas.article_processor import ProcessResponse
        from models.wordpress_site import WordPressSite

        db = self.SessionLocal()
        job = worker_svc.create_or_get_job(
            db,
            self.emp_id,
            idempotency_key=f"{self.emp_id}:38026531:10619693301:att-regression",
            target_url="https://homebusinessmag.com",
        )
        worker_svc.update_job_status(db, job.id, self.emp_id, "logged_in")
        db.close()

        fake_doc = {
            "filename": "regression.docx",
            "character_count": 120,
            "word_count": 20,
            "paragraph_count": 2,
            "extracted_text": "Regression Title\n\nBody text about test keyphrase in natural prose.",
            "extracted_html": "<h2>Overview</h2><p>Body text about test keyphrase in natural prose.</p>",
            "headings": [],
            "hyperlinks": [],
            "links": [],
            "embedded_images": [],
        }
        fake_site = WordPressSite(
            id=2,
            name="HomeBusinessMag",
            url="https://homebusinessmag.com",
            username="",
            app_password="",
        )
        html_content = "<p>CAT: Tele-Marketing</p><p>AUTHOR: Richard Henderson, Publisher, HBM</p>"
        att_list = [{"id": "att-regression", "sgid": "att-regression", "filename": "regression.docx", "url": "https://bc/regression.docx"}]

        with patch.object(core_db, "SessionLocal", self.SessionLocal), \
             patch.object(processor.site_service, "get_site", return_value=fake_site), \
             patch.object(processor.bc_service, "get_connection_status", return_value={"connected": True}), \
             patch.object(processor.bc_service, "get_valid_token", return_value="tok"), \
             patch.object(processor.bc_service, "get_current_employee_id", return_value=self.emp_id), \
             patch.object(processor.bc_service, "get_project", new=AsyncMock(return_value={"id": 38026531, "name": "Home Business"})), \
             patch.object(processor.bc_service, "get_message", new=AsyncMock(return_value={"id": 10619693301, "subject": "Regression Subj", "content": html_content, "attachments": att_list})), \
             patch.object(processor.doc_service, "download_and_extract", new=AsyncMock(return_value=fake_doc)), \
             patch.object(processor.gemini_service, "is_configured", return_value=True), \
             patch.object(processor.gemini_service, "generate_seo", new=AsyncMock(return_value={
                 "seo_title": "Regression Title",
                 "focus_keyphrase": "test keyphrase",
                 "meta_description": "Test meta description covering test keyphrase clearly.",
                 "keyphrase_synonyms": ["keyphrase variant"],
                 "slug": "regression-title",
                 "tags": ["tele-marketing"],
             })), \
             patch.object(processor.yoast_service, "analyze", new=AsyncMock(return_value={
                 "status": "ok",
                 "seo_score": "good",
                 "readability_score": "good",
                 "results": [],
                 "seo_assessments": [],
                 "readability_assessments": [],
             })):
            res = asyncio.run(
                processor.process(
                    project_id=38026531,
                    message_id=10619693301,
                    attachment_id="att-regression",
                    author_id=None,
                    image_provider="envato",
                    site_id=2,
                    pause_at_image=True,
                    employee_id=self.emp_id,
                )
            )
            resp = ProcessResponse(**res)

        self.assertEqual(resp.status, "paused_image")
        self.assertEqual(resp.author_name, "Richard Henderson")
        self.assertEqual(resp.author_designation, "Publisher, HBM")
        self.assertEqual(resp.ai_result.author_designation, "Publisher, HBM")


if __name__ == "__main__":
    unittest.main()
