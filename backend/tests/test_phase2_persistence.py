import json
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR.name, 'test_phase2.db')}"

from core.database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
import models.employee  # noqa: F401, E402
import models.report  # noqa: F401, E402
import models.wp_worker  # noqa: F401, E402
from models.employee import Employee  # noqa: E402
from models.report import WorkflowReport  # noqa: E402
from models.wp_worker import WpBrowserJob  # noqa: E402
from services import wp_worker_service as worker_svc  # noqa: E402


class TestPhase2Persistence(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp_dir.name, "phase2.db")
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
            email="phase2@espialsolutions.com",
            full_name="Phase Two",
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

    def test_legacy_migration_preserves_existing_post_225087(self):
        tmp = tempfile.TemporaryDirectory()
        eng = create_engine(f"sqlite:///{os.path.join(tmp.name, 'legacy_jobs.db')}")
        with eng.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE wp_browser_jobs ("
                    "id VARCHAR(64) PRIMARY KEY, employee_id INTEGER NOT NULL, "
                    "idempotency_key VARCHAR(255) UNIQUE NOT NULL, target_url VARCHAR(255) NOT NULL, "
                    "status VARCHAR(32) NOT NULL, draft_payload TEXT, wp_post_id INTEGER, "
                    "wp_post_status VARCHAR(32), draft_url VARCHAR(500), edit_url VARCHAR(500), "
                    "error_message TEXT, expires_at TIMESTAMP NOT NULL, "
                    "created_at TIMESTAMP NOT NULL, updated_at TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO wp_browser_jobs VALUES ("
                    "'legacy-1', 1, 'idem-225087', 'https://homebusinessmag.com', 'completed', "
                    "'{\"title\":\"What Cashback Really Pays Back\",\"category_primary\":\"Lending and Loans\"}', "
                    "225087, 'draft', 'https://homebusinessmag.com/?p=225087', "
                    "'https://homebusinessmag.com/wp-admin/post.php?post=225087&action=edit', "
                    "NULL, '2026-12-31 00:00:00', '2026-12-20 00:00:00', '2026-12-20 00:00:00')"
                )
            )
        worker_svc.ensure_wp_worker_schema(eng)
        cols = {c["name"] for c in inspect(eng).get_columns("wp_browser_jobs")}
        for required in (
            "basecamp_project_id",
            "stage_statuses_json",
            "seo_metadata_json",
            "yoast_analysis_json",
            "qa_checklist_json",
            "qa_status",
            "expert_name",
            "assigned_categories_json",
            "featured_media_id",
            "image_blob_path",
            "verification_json",
        ):
            self.assertIn(required, cols)

        # Verify legacy row intact and serialized honestly (no fake PASSED/completed stages)
        LegSession = sessionmaker(bind=eng)
        ldb = LegSession()
        job = ldb.query(WpBrowserJob).filter(WpBrowserJob.id == "legacy-1").first()
        ser = worker_svc.serialize_job_for_dashboard(job)
        self.assertEqual(ser["wp_post_id"], 225087)
        self.assertEqual(ser["wp_post_status"], "draft")
        self.assertEqual(ser["requested_categories"]["primary"], "Lending and Loans")
        self.assertEqual(ser["stage_statuses"]["wp_draft"], "completed")
        for unverified in ("docx_download", "docx_extraction", "duplicate_check", "gemini_content", "seo_metadata", "links_processing", "yoast_validation", "featured_image", "qa_verification"):
            self.assertEqual(ser["stage_statuses"][unverified], "not_verifiable")
        self.assertIsNone(ser["qa_status"])
        self.assertIsNone(ser["yoast_analysis"])
        ldb.close()
        eng.dispose()
        tmp.cleanup()

    def test_full_context_persistence_ephemeral_image_and_report_creation(self):
        db = self.SessionLocal()
        try:
            job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p2-full-1")
            job_id = job.id
            other_job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p2-other")
            other_id = other_job.id

            img_bytes = b"\xff\xd8\xff\xe0fake-jpeg-data"
            img_path = worker_svc.save_ephemeral_job_image(job_id, img_bytes, "jpg")
            self.assertTrue(Path(img_path).is_file())

            worker_svc.persist_job_context(
                db,
                job_id,
                self.emp_id,
                basecamp_project_id=10,
                basecamp_message_id=20,
                basecamp_attachment_id="att-30",
                article_title="Lending Gap Explained",
                article_filename="lending.docx",
                stage_statuses={
                    "docx_download": "completed",
                    "docx_extraction": "completed",
                    "duplicate_check": "not_verifiable",
                    "gemini_content": "completed",
                    "seo_metadata": "completed",
                    "links_processing": "completed",
                    "yoast_validation": "warning",
                    "featured_image": "processing",
                    "wp_draft": "pending",
                    "qa_verification": "pending",
                },
                stages=["Step 1 ok", "Step 2 ok"],
                seo_metadata={
                    "focus_keyphrase": "lending gap",
                    "synonyms": "financing shortfall",
                    "seo_title": "Lending Gap Explained for Owners",
                    "slug": "lending-gap-explained",
                    "meta_description": "x" * 145,
                    "excerpt": "x" * 145,
                },
                yoast_analysis={"status": "WARNING", "score": 64},
                author_name="Jane Editor",
                expert_name="Dr. Sam Lee",
                expert_credentials="CPA",
                tags=["SBA loans", "cash flow"],
                requested_categories={"primary": "Lending and Loans", "featured": False, "all": ["Lending and Loans"]},
                featured_image_meta={"filename": "us.jpg", "content_type": "image/jpeg", "alt_text": "lending gap", "source": "upload"},
                image_blob_path=img_path,
            )
            worker_svc.set_job_draft_payload(
                db,
                job_id,
                self.emp_id,
                {
                    "title": "Lending Gap Explained",
                    "status": "publish",  # Must be forced to draft
                    "featured_image": {"filename": "us.jpg", "content_type": "image/jpeg", "base64": "ZmFrZQ=="},
                },
            )
            tok, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=job_id)
        finally:
            db.close()

        hdr = {"Authorization": f"Bearer {tok}"}

        # Cross-job image access blocked (403)
        self.assertEqual(self.client.get(f"/api/wp-worker/jobs/{other_id}/image", headers=hdr).status_code, 403)

        # Same-job image served accurately
        img_resp = self.client.get(f"/api/wp-worker/jobs/{job_id}/image", headers=hdr)
        self.assertEqual(img_resp.status_code, 200)
        self.assertEqual(img_resp.content, img_bytes)
        self.assertEqual(img_resp.headers.get("content-type"), "image/jpeg")

        # Preflight stored
        pf = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/preflight",
            headers=hdr,
            json={"slug_conflicts": [], "limitations": ["_yoast_wpseo_focuskw not readable"]},
        )
        self.assertEqual(pf.status_code, 200)

        # Complete with verified WP metadata
        comp = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/status",
            headers=hdr,
            json={
                "status": "completed",
                "wp_post_id": 225300,
                "wp_post_status": "draft",
                "draft_url": "https://homebusinessmag.com/?p=225300",
                "edit_url": "https://homebusinessmag.com/wp-admin/post.php?post=225300&action=edit",
                "featured_media_id": 9988,
                "assigned_categories": [{"id": 42, "name": "Lending and Loans", "slug": "lending-and-loans"}],
                "author_id": 7,
                "verification": {"seo_metadata_saved": False, "dropped_meta_keys": ["_yoast_wpseo_focuskw"]},
                "qa_status": "warning",
            },
        )
        self.assertEqual(comp.status_code, 200)
        self.assertEqual(comp.json()["status"], "completed")

        # Verify ephemeral image deleted, base64 stripped, real stages preserved, report saved once
        db = self.SessionLocal()
        try:
            saved = worker_svc.get_job(db, job_id, self.emp_id)
            self.assertFalse(Path(img_path).exists())
            self.assertIsNone(saved.image_blob_path)
            self.assertNotIn("base64", saved.draft_payload or "")

            ser = worker_svc.serialize_job_for_dashboard(saved)
            self.assertEqual(ser["basecamp_project_id"], 10)
            self.assertEqual(ser["basecamp_message_id"], 20)
            self.assertEqual(ser["basecamp_attachment_id"], "att-30")
            self.assertEqual(ser["seo_metadata"]["focus_keyphrase"], "lending gap")
            self.assertEqual(ser["expert_name"], "Dr. Sam Lee")
            self.assertEqual(ser["expert_credentials"], "CPA")
            self.assertEqual(ser["tags"], ["SBA loans", "cash flow"])
            self.assertEqual(ser["featured_media_id"], 9988)
            self.assertEqual(ser["assigned_categories"][0]["name"], "Lending and Loans")
            self.assertEqual(ser["stage_statuses"]["duplicate_check"], "not_verifiable")
            self.assertEqual(ser["stage_statuses"]["yoast_validation"], "warning")
            self.assertEqual(ser["stage_statuses"]["featured_image"], "completed")
            self.assertEqual(ser["stage_statuses"]["wp_draft"], "completed")
            self.assertEqual(ser["stage_statuses"]["qa_verification"], "warning")
            self.assertEqual(ser["verification"]["dropped_meta_keys"], ["_yoast_wpseo_focuskw"])

            reports = db.query(WorkflowReport).filter(WorkflowReport.wordpress_post_id == 225300).all()
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0].primary_category, "Lending and Loans")
            self.assertEqual(reports[0].focus_keyphrase, "lending gap")

            # Idempotent report helper must not duplicate
            worker_svc._persist_hbm_workflow_report_if_missing(db, saved)
            self.assertEqual(
                db.query(WorkflowReport).filter(WorkflowReport.wordpress_post_id == 225300).count(),
                1,
            )
        finally:
            db.close()

    def test_cancel_cleans_up_ephemeral_image_and_preserves_failure_honesty(self):
        db = self.SessionLocal()
        try:
            job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p2-cancel-1")
            img_path = worker_svc.save_ephemeral_job_image(job.id, b"pngbytes", "png")
            worker_svc.persist_job_context(db, job.id, self.emp_id, image_blob_path=img_path)
            worker_svc.cancel_job(db, job.id, self.emp_id)
            self.assertFalse(Path(img_path).exists())
        finally:
            db.close()

    def test_legacy_job_reconciles_with_matching_wizard_session_read_only(self):
        sessions_tmp = tempfile.TemporaryDirectory()
        orig_dir = worker_svc._LEGACY_WIZARD_SESSIONS_DIR
        worker_svc._LEGACY_WIZARD_SESSIONS_DIR = Path(sessions_tmp.name)
        db = self.SessionLocal()
        try:
            idem = f"{self.emp_id}:38026531:10606954747:att-legacy-1"
            sid = worker_svc._derive_legacy_session_id(idem)
            session_file = Path(sessions_tmp.name) / f"{sid}.json"
            session_file.write_text(
                json.dumps({
                    "author_name": "Shelby Cara",
                    "category_info": {"primary": "London", "featured": True, "all": ["London", "Featured"]},
                    "doc_result": {"filename": "email-agencies.docx"},
                    "stage_statuses": {
                        "docx_download": "completed",
                        "docx_extraction": "completed",
                        "duplicate_check": "completed",
                        "gemini_content": "completed",
                        "seo_metadata": "completed",
                        "links_processing": "completed",
                        "yoast_validation": "completed",
                        "featured_image": "pending",
                        "wp_draft": "pending",
                        "qa_verification": "pending",
                    },
                    "duplicate_status_dict": {
                        "status": "PASSED",
                        "data": {
                            "duplicate": False,
                            "unchecked": False,
                            "reason": "Skipped backend REST duplicate check for HBM browser workflow.",
                        },
                    },
                    "ai_result": {
                        "title": "7 Best Email Marketing Agencies In London",
                        "focus_keyphrase": "Email Marketing Agencies",
                        "seo_title": "Email Marketing Agencies In London: 7 Best",
                        "synonyms": "email marketing firms",
                        "slug": "email-marketing-agencies-7-best-london",
                        "meta_description": "Discover the 7 best email marketing agencies in London.",
                        "excerpt": "Discover the 7 best email marketing agencies in London.",
                    },
                    "yoast_status_dict": {"status": "PASSED"},
                    "stages": ["Stage A ok", "Stage B ok"],
                }),
                encoding="utf-8",
            )
            job = WpBrowserJob(
                id="legacy-reconcile-1",
                employee_id=self.emp_id,
                idempotency_key=idem,
                target_url="https://homebusinessmag.com",
                status="completed",
                wp_post_id=225176,
                wp_post_status="draft",
                draft_url="https://homebusinessmag.com/?p=225176",
                edit_url="https://homebusinessmag.com/wp-admin/post.php?post=225176&action=edit",
                draft_payload=json.dumps({
                    "title": "7 Best Email Marketing Agencies In London",
                    "slug": "email-marketing-agencies-7-best-london",
                    "category_primary": "London",
                    "featured_image": {
                        "filename": "us.jpg",
                        "content_type": "image/jpeg",
                        "base64": "ZmFrZQ==",
                        "alt_text": "Email Marketing Agencies",
                    },
                }),
                expires_at=worker_svc._utcnow(),
            )
            db.add(job)
            db.commit()
            db.refresh(job)

            ser = worker_svc.serialize_job_for_dashboard(job)
            for verified_key in (
                "docx_download", "docx_extraction", "gemini_content",
                "seo_metadata", "links_processing", "yoast_validation", "wp_draft",
            ):
                self.assertEqual(ser["stage_statuses"][verified_key], "completed")
            for unverifiable_key in ("duplicate_check", "featured_image", "qa_verification"):
                self.assertEqual(ser["stage_statuses"][unverifiable_key], "not_verifiable")

            self.assertEqual(ser["seo_metadata"]["focus_keyphrase"], "Email Marketing Agencies")
            self.assertEqual(ser["author_name"], "Shelby Cara")
            self.assertEqual(ser["requested_categories"]["all"], ["London", "Featured"])
            self.assertEqual(ser["yoast_analysis"]["status"], "PASSED")
            self.assertEqual(ser["featured_image_meta"]["filename"], "us.jpg")
            self.assertNotIn("base64", ser["featured_image_meta"])
            self.assertEqual(ser["article_filename"], "email-agencies.docx")
            # Read-only guarantee: DB columns remain untouched
            self.assertIsNone(job.stage_statuses_json)
            self.assertIsNone(job.seo_metadata_json)
        finally:
            db.close()
            worker_svc._LEGACY_WIZARD_SESSIONS_DIR = orig_dir
            sessions_tmp.cleanup()

    def test_legacy_job_without_wizard_session_marks_unverified_not_verifiable(self):
        sessions_tmp = tempfile.TemporaryDirectory()
        orig_dir = worker_svc._LEGACY_WIZARD_SESSIONS_DIR
        worker_svc._LEGACY_WIZARD_SESSIONS_DIR = Path(sessions_tmp.name)
        db = self.SessionLocal()
        try:
            job = WpBrowserJob(
                id="legacy-no-session-1",
                employee_id=self.emp_id,
                idempotency_key=f"{self.emp_id}:99:88:missing-att",
                target_url="https://homebusinessmag.com",
                status="completed",
                wp_post_id=225999,
                wp_post_status="draft",
                expires_at=worker_svc._utcnow(),
            )
            db.add(job)
            db.commit()
            db.refresh(job)

            ser = worker_svc.serialize_job_for_dashboard(job)
            self.assertEqual(ser["stage_statuses"]["wp_draft"], "completed")
            for k in (
                "docx_download", "docx_extraction", "duplicate_check",
                "gemini_content", "seo_metadata", "links_processing",
                "yoast_validation", "featured_image", "qa_verification",
            ):
                self.assertEqual(ser["stage_statuses"][k], "not_verifiable")
        finally:
            db.close()
            worker_svc._LEGACY_WIZARD_SESSIONS_DIR = orig_dir
            sessions_tmp.cleanup()

    def test_update_job_status_transitions_processing_image_to_not_verifiable(self):
        db = self.SessionLocal()
        try:
            job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p2-img-transition")
            worker_svc.persist_job_context(
                db,
                job.id,
                self.emp_id,
                stage_statuses={
                    "docx_download": "completed",
                    "docx_extraction": "completed",
                    "duplicate_check": "not_verifiable",
                    "featured_image": "processing",
                    "wp_draft": "pending",
                },
            )
            updated = worker_svc.update_job_status(
                db,
                job.id,
                self.emp_id,
                status="completed",
                wp_post_id=225901,
                wp_post_status="draft",
            )
            ser = worker_svc.serialize_job_for_dashboard(updated)
            self.assertEqual(ser["stage_statuses"]["wp_draft"], "completed")
            self.assertEqual(ser["stage_statuses"]["featured_image"], "not_verifiable")
            self.assertEqual(ser["stage_statuses"]["qa_verification"], "not_verifiable")
        finally:
            db.close()

    def test_inline_images_endpoint_preflight_and_failed_draft_recovery(self):
        db = self.SessionLocal()
        try:
            job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p4-inline-1")
            job_id = job.id
            other = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="p4-inline-other")
            other_id = other.id

            inline_bytes = b"\x89PNG\r\n\x1a\ninline-test"
            inline_path = worker_svc.save_ephemeral_inline_image(job_id, 0, inline_bytes, "png")
            self.assertTrue(Path(inline_path).is_file())

            worker_svc.set_job_draft_payload(
                db,
                job_id,
                self.emp_id,
                {
                    "title": "Inline & Recovery Test",
                    "status": "draft",
                    "inline_images": [
                        {"index": 0, "filename": "chart.png", "content_type": "image/png", "alt_text": "chart"}
                    ],
                },
            )
            tok, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=job_id)
        finally:
            db.close()

        hdr = {"Authorization": f"Bearer {tok}"}

        # Cross-job inline image fetch must return 403
        self.assertEqual(
            self.client.get(f"/api/wp-worker/jobs/{other_id}/inline-images/0", headers=hdr).status_code,
            403,
        )

        # Same-job inline image fetch returns exact PNG bytes
        in_resp = self.client.get(f"/api/wp-worker/jobs/{job_id}/inline-images/0", headers=hdr)
        self.assertEqual(in_resp.status_code, 200)
        self.assertEqual(in_resp.content, inline_bytes)
        self.assertEqual(in_resp.headers.get("content-type"), "image/png")

        # Clean preflight marks duplicate_check completed; conflict marks failed
        pf_clean = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/preflight",
            headers=hdr,
            json={"slug_conflicts": [], "title_conflicts": [], "duplicate_check_verified": True},
        )
        self.assertEqual(pf_clean.status_code, 200)
        db = self.SessionLocal()
        try:
            s1 = worker_svc.serialize_job_for_dashboard(worker_svc.get_job(db, job_id, self.emp_id))
            self.assertEqual(s1["stage_statuses"]["duplicate_check"], "completed")
        finally:
            db.close()

        # Server rejects 'completed' if verification says draft_recovery failed, and cleans inline file
        bad_comp = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/status",
            headers=hdr,
            json={
                "status": "completed",
                "wp_post_id": 226999,
                "wp_post_status": "draft",
                "verification": {"draft_recovery_attempted": True, "draft_recovery_succeeded": False},
            },
        )
        self.assertEqual(bad_comp.status_code, 200)
        self.assertEqual(bad_comp.json()["status"], "failed")
        self.assertFalse(Path(inline_path).exists())


if __name__ == "__main__":
    unittest.main()
