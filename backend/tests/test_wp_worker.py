import os
import tempfile
import unittest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR.name, 'test_wp_worker.db')}"

from core.database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
import models.employee  # noqa: F401, E402
import models.wp_worker  # noqa: F401, E402
from models.employee import Employee  # noqa: E402
import services.wp_worker_service as worker_svc  # noqa: E402
import local_wp_worker  # noqa: E402


class TestWpWorkerService(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=self.engine)
        SessionLocal = sessionmaker(bind=self.engine)
        self.db = SessionLocal()
        emp = Employee(
            email="worker_test@espialsolutions.com",
            full_name="Worker Test",
            password_hash="hash",
            role="employee",
            is_active=True,
        )
        self.db.add(emp)
        self.db.commit()
        self.db.refresh(emp)
        self.emp_id = emp.id

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_token_issue_auth_heartbeat_and_revoke(self):
        raw, _ = worker_svc.create_worker_token(self.db, self.emp_id)
        self.assertTrue(raw.startswith("hbmw_"))
        self.assertFalse(worker_svc.is_worker_online(self.db, self.emp_id))

        authed = worker_svc.authenticate_worker_token(self.db, raw)
        self.assertIsNotNone(authed)
        self.assertTrue(worker_svc.is_worker_online(self.db, self.emp_id))

        revoked = worker_svc.revoke_worker_tokens(self.db, self.emp_id)
        self.assertEqual(revoked, 1)
        self.assertIsNone(worker_svc.authenticate_worker_token(self.db, raw))
        self.assertFalse(worker_svc.is_worker_online(self.db, self.emp_id))

    def test_rejects_unexpected_target_url(self):
        with self.assertRaises(ValueError):
            worker_svc.create_or_get_job(
                self.db,
                self.emp_id,
                idempotency_key="k1",
                target_url="https://evil.example.com",
            )

    def test_idempotency_prevents_duplicate_jobs(self):
        j1 = worker_svc.create_or_get_job(self.db, self.emp_id, idempotency_key="article-123")
        j2 = worker_svc.create_or_get_job(self.db, self.emp_id, idempotency_key="article-123")
        self.assertEqual(j1.id, j2.id)

    def test_enforces_draft_only_payload_and_completion_verification(self):
        job = worker_svc.create_or_get_job(self.db, self.emp_id, idempotency_key="article-456")
        claimed = worker_svc.claim_next_job(self.db, self.emp_id)
        self.assertEqual(claimed.status, "awaiting_login")

        updated = worker_svc.set_job_draft_payload(
            self.db, job.id, self.emp_id, {"title": "Test", "status": "publish"}
        )
        self.assertIn('"status": "draft"', updated.draft_payload)

        # Reject completion if wp_post_status != "draft"
        bad_complete = worker_svc.update_job_status(
            self.db, job.id, self.emp_id, "completed", wp_post_id=10, wp_post_status="publish"
        )
        self.assertEqual(bad_complete.status, "failed")

        # Accept completion when wp_post_status == "draft"
        good_complete = worker_svc.update_job_status(
            self.db, job.id, self.emp_id, "completed", wp_post_id=10, wp_post_status="draft"
        )
        self.assertEqual(good_complete.status, "completed")

    def test_cancel_job(self):
        job = worker_svc.create_or_get_job(self.db, self.emp_id, idempotency_key="article-789")
        cancelled = worker_svc.cancel_job(self.db, job.id, self.emp_id)
        self.assertEqual(cancelled.status, "cancelled")

    def test_local_worker_rejects_non_hbm_target(self):
        mock_client = MagicMock()
        local_wp_worker.process_job(
            mock_client,
            "http://localhost:8000",
            "hbmw_test",
            {"job_id": "j1", "target_url": "https://espialsolutions.com"},
        )
        mock_client.post.assert_called_once()
        body = mock_client.post.call_args.kwargs["json"]
        self.assertEqual(body["status"], "failed")
        self.assertIn("Security Violation", body["error_message"])


class TestWpWorkerApiIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp_dir.name, "api_integration.db")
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
            email="api_int@espialsolutions.com",
            full_name="API Integration",
            password_hash="hash",
            role="employee",
            is_active=True,
        )
        db.add(emp)
        db.commit()
        db.refresh(emp)
        self.emp_id = emp.id
        self.raw_token, _ = worker_svc.create_worker_token(db, self.emp_id)
        db.close()

    def tearDown(self):
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmp_dir.cleanup()

    def test_full_worker_api_lifecycle(self):
        headers = {"Authorization": f"Bearer {self.raw_token}"}

        # 1. Worker heartbeat
        hb = self.client.post("/api/wp-worker/heartbeat", headers=headers)
        self.assertEqual(hb.status_code, 200)
        self.assertEqual(hb.json(), {"ok": True, "employee_id": self.emp_id})

        # 2. Empty job queue
        nxt_empty = self.client.get("/api/wp-worker/jobs/next", headers=headers)
        self.assertEqual(nxt_empty.status_code, 200)
        self.assertIsNone(nxt_empty.json()["job"])

        # 3. Create job & claim it
        db = self.SessionLocal()
        job = worker_svc.create_or_get_job(db, self.emp_id, "api-int-1")
        db.close()

        nxt = self.client.get("/api/wp-worker/jobs/next", headers=headers)
        self.assertEqual(nxt.status_code, 200)
        self.assertEqual(nxt.json()["job"]["job_id"], job.id)
        self.assertEqual(nxt.json()["job"]["status"], "awaiting_login")

        # 4. Login status update
        login_res = self.client.post(
            f"/api/wp-worker/jobs/{job.id}/status",
            headers=headers,
            json={"status": "logged_in"},
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertEqual(login_res.json()["status"], "logged_in")

        # 5. Draft payload enforcement when status="publish" is supplied
        db = self.SessionLocal()
        worker_svc.set_job_draft_payload(db, job.id, self.emp_id, {"title": "Safe Test", "status": "publish"})
        db.close()

        poll = self.client.get(f"/api/wp-worker/jobs/{job.id}/poll", headers=headers)
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(poll.json()["draft_payload"]["status"], "draft")

        # 6. Reject completion if wp_post_status != "draft"
        bad_comp = self.client.post(
            f"/api/wp-worker/jobs/{job.id}/status",
            headers=headers,
            json={"status": "completed", "wp_post_id": 101, "wp_post_status": "publish"},
        )
        self.assertEqual(bad_comp.status_code, 200)
        self.assertEqual(bad_comp.json()["status"], "failed")

        # 7. Successful completion only with wp_post_status="draft"
        good_comp = self.client.post(
            f"/api/wp-worker/jobs/{job.id}/status",
            headers=headers,
            json={"status": "completed", "wp_post_id": 101, "wp_post_status": "draft"},
        )
        self.assertEqual(good_comp.status_code, 200)
        self.assertEqual(good_comp.json()["status"], "completed")

        # 8. Cancellation & token revocation
        db = self.SessionLocal()
        job2 = worker_svc.create_or_get_job(db, self.emp_id, "api-int-2")
        worker_svc.cancel_job(db, job2.id, self.emp_id)
        worker_svc.revoke_worker_tokens(db, self.emp_id)
        db.close()

        revoked_hb = self.client.post("/api/wp-worker/heartbeat", headers=headers)
        self.assertEqual(revoked_hb.status_code, 401)

    def test_unauthorized_and_expired_token_rejected(self):
        # Missing token -> 401
        self.assertEqual(self.client.post("/api/wp-worker/heartbeat").status_code, 401)
        # Invalid token -> 401
        self.assertEqual(
            self.client.post("/api/wp-worker/heartbeat", headers={"Authorization": "Bearer invalid"}).status_code,
            401,
        )
        # Expired token -> 401
        db = self.SessionLocal()
        exp_raw, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=-5)
        db.close()
        self.assertEqual(
            self.client.post("/api/wp-worker/heartbeat", headers={"Authorization": f"Bearer {exp_raw}"}).status_code,
            401,
        )

    def test_hbm_handoff_job_works_without_local_worker_online(self):
        db = self.SessionLocal()
        self.assertFalse(worker_svc.is_worker_online(db, self.emp_id))
        job = worker_svc.create_or_get_job(
            db, self.emp_id, idempotency_key="hbm-no-worker-1", target_url="https://homebusinessmag.com"
        )
        self.assertEqual(job.status, "queued")
        self.assertEqual(job.target_url, "https://homebusinessmag.com")
        db.close()

    def test_cors_preflight_allows_homebusinessmag_origin(self):
        preflight = self.client.options(
            "/api/wp-worker/jobs/test-job-id/status",
            headers={
                "Origin": "https://homebusinessmag.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, content-type",
            },
        )
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), "https://homebusinessmag.com")

    def test_completed_job_does_not_overwrite_on_set_draft_payload(self):
        db = self.SessionLocal()
        job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="completed-idem-1")
        worker_svc.update_job_status(
            db, job.id, self.emp_id, "completed", wp_post_id=225080, wp_post_status="draft"
        )
        res = worker_svc.set_job_draft_payload(db, job.id, self.emp_id, {"title": "New", "status": "draft"})
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.wp_post_id, 225080)
        db.close()

    def test_latest_completed_job_query_returns_persisted_post(self):
        from models.wp_worker import WpBrowserJob
        db = self.SessionLocal()
        job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key="restore-225087")
        worker_svc.set_job_draft_payload(db, job.id, self.emp_id, {"title": "What Cashback Really Pays Back", "status": "draft"})
        worker_svc.update_job_status(
            db, job.id, self.emp_id, "completed", wp_post_id=225087, wp_post_status="draft",
            draft_url="https://homebusinessmag.com/?p=225087",
            edit_url="https://homebusinessmag.com/wp-admin/post.php?post=225087&action=edit",
        )
        latest = (
            db.query(WpBrowserJob)
            .filter(WpBrowserJob.employee_id == self.emp_id, WpBrowserJob.status == "completed")
            .order_by(WpBrowserJob.updated_at.desc())
            .first()
        )
        self.assertIsNotNone(latest)
        self.assertEqual(latest.wp_post_id, 225087)
        self.assertEqual(latest.wp_post_status, "draft")
        db.close()

    def test_stage8_resume_refreshes_token_same_job_and_preserves_creating_draft_without_duplicate_post(self):
        from models.wp_worker import WpBrowserJob
        from core.database import SessionLocal as _Unused  # noqa: F401
        db = self.SessionLocal()

        # 1. Create initial job (simulating Process Workflow) and authenticate as bookmarklet
        idem = f"{self.emp_id}:38026531:10635440220:att-ig-1"
        job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key=idem, target_url="https://homebusinessmag.com")
        job_id = job.id
        tok1, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=job_id)
        db.close()

        # Bookmarklet marks job logged_in
        r_login = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/status",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"status": "logged_in"},
        )
        self.assertEqual(r_login.status_code, 200)
        self.assertEqual(r_login.json()["status"], "logged_in")

        # 2. Simulate Stage 8 image approval resuming the SAME job (no second job created)
        db = self.SessionLocal()
        resumed_job = worker_svc.create_or_get_job(db, self.emp_id, idempotency_key=idem, target_url="https://homebusinessmag.com")
        self.assertEqual(resumed_job.id, job_id)
        worker_svc.set_job_draft_payload(
            db,
            resumed_job.id,
            self.emp_id,
            {"title": "Grow on Instagram", "content": "<p>Body</p>", "status": "publish"},
        )
        # Fresh job-scoped token issued after image approval revokes old tok1
        tok2, _ = worker_svc.create_worker_token(db, self.emp_id, ttl_minutes=10, job_id=resumed_job.id)
        total_jobs = db.query(WpBrowserJob).filter(WpBrowserJob.idempotency_key == idem).count()
        self.assertEqual(total_jobs, 1)
        db.close()

        # Old token is revoked
        self.assertEqual(
            self.client.get(f"/api/wp-worker/jobs/{job_id}/poll", headers={"Authorization": f"Bearer {tok1}"}).status_code,
            401,
        )

        # 3. Bookmarklet reruns with fresh tok2: POST /status {logged_in} must NOT downgrade creating_draft -> logged_in
        r_rerun = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/status",
            headers={"Authorization": f"Bearer {tok2}"},
            json={"status": "logged_in"},
        )
        self.assertEqual(r_rerun.status_code, 200)
        self.assertEqual(r_rerun.json()["status"], "creating_draft")

        # Poll returns draft_payload enforced to draft
        r_poll = self.client.get(f"/api/wp-worker/jobs/{job_id}/poll", headers={"Authorization": f"Bearer {tok2}"})
        self.assertEqual(r_poll.status_code, 200)
        self.assertEqual(r_poll.json()["draft_payload"]["status"], "draft")

        # Complete draft and consume single-use tok2
        r_done = self.client.post(
            f"/api/wp-worker/jobs/{job_id}/status",
            headers={"Authorization": f"Bearer {tok2}"},
            json={"status": "completed", "wp_post_id": 225700, "wp_post_status": "draft"},
        )
        self.assertEqual(r_done.status_code, 200)
        self.assertEqual(r_done.json()["status"], "completed")
        self.assertEqual(
            self.client.post(
                f"/api/wp-worker/jobs/{job_id}/status",
                headers={"Authorization": f"Bearer {tok2}"},
                json={"status": "completed", "wp_post_id": 225701, "wp_post_status": "draft"},
            ).status_code,
            401,
        )

    def test_reuse_if_active_keeps_polling_token_alive_for_image_fetch_and_rotates_stale(self):
        from datetime import datetime, timedelta, timezone
        from api.routes.auth import get_current_employee
        from models.employee import Employee
        from models.wp_worker import WpWorkerToken

        db = self.SessionLocal()
        emp = Employee(
            full_name="Handoff User",
            email="handoff@espial.test",
            password_hash="x",
            role="employee",
            is_active=True,
        )
        db.add(emp)
        db.commit()
        db.refresh(emp)
        emp_id = emp.id
        db.expunge(emp)

        job = worker_svc.create_or_get_job(db, emp_id, idempotency_key=f"{emp_id}:reuse-active-1")
        job_id = job.id
        tok1, rec1 = worker_svc.create_worker_token(db, emp_id, ttl_minutes=10, job_id=job_id)
        rec1.last_seen_at = datetime.now(timezone.utc)
        db.commit()
        img_path = worker_svc.save_ephemeral_job_image(job_id, b"\xff\xd8\xff\xe0TEST_JPEG", "jpg")
        worker_svc.persist_job_context(db, job_id, emp_id, image_blob_path=img_path)
        worker_svc.set_job_draft_payload(db, job_id, emp_id, {"title": "Active Poll Reuse", "status": "draft"})
        db.close()

        app.dependency_overrides[get_current_employee] = lambda: emp
        try:
            # 1. Active polling token should NOT be revoked when reuse_if_active=true
            r_reuse = self.client.post(f"/api/wp-worker/jobs/{job_id}/handoff-token?reuse_if_active=true")
            self.assertEqual(r_reuse.status_code, 200)
            self.assertTrue(r_reuse.json()["active_token_reused"])
            self.assertIsNone(r_reuse.json()["handoff_token"])

            # Existing active token MUST still fetch approved featured image (200 OK, not 401)
            r_img = self.client.get(f"/api/wp-worker/jobs/{job_id}/image", headers={"Authorization": f"Bearer {tok1}"})
            self.assertEqual(r_img.status_code, 200)
            self.assertEqual(r_img.content, b"\xff\xd8\xff\xe0TEST_JPEG")

            # 2. If token is stale (e.g. timed out > 65s ago), reuse_if_active=true rotates to a fresh token
            db = self.SessionLocal()
            tok_row = db.query(WpWorkerToken).filter(WpWorkerToken.job_id == job_id, WpWorkerToken.revoked_at.is_(None)).first()
            tok_row.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=120)
            db.commit()
            db.close()

            r_rotate = self.client.post(f"/api/wp-worker/jobs/{job_id}/handoff-token?reuse_if_active=true")
            self.assertEqual(r_rotate.status_code, 200)
            self.assertFalse(r_rotate.json()["active_token_reused"])
            fresh_tok = r_rotate.json()["handoff_token"]
            self.assertTrue(fresh_tok and fresh_tok.startswith("hbmw_"))

            # Stale tok1 is now revoked (401); fresh_tok succeeds on /image (200 OK)
            self.assertEqual(
                self.client.get(f"/api/wp-worker/jobs/{job_id}/image", headers={"Authorization": f"Bearer {tok1}"}).status_code,
                401,
            )
            r_img2 = self.client.get(f"/api/wp-worker/jobs/{job_id}/image", headers={"Authorization": f"Bearer {fresh_tok}"})
            self.assertEqual(r_img2.status_code, 200)
            self.assertEqual(r_img2.content, b"\xff\xd8\xff\xe0TEST_JPEG")
        finally:
            app.dependency_overrides.pop(get_current_employee, None)
            # Cleanup ephemeral image
            try:
                os.remove(img_path)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
