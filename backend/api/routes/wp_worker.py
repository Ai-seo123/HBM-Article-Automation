import json
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.database import get_db
from api.routes.auth import get_current_employee
from models.employee import Employee
from models.wp_worker import WpWorkerToken
import services.wp_worker_service as worker_svc

router = APIRouter(prefix="/api/wp-worker", tags=["WordPress Browser Worker"])


def _get_worker_token(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> WpWorkerToken:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing worker bearer token.")
    raw = authorization[7:].strip()
    token = worker_svc.authenticate_worker_token(db, raw)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid, expired, or revoked worker token.")
    return token


class JobStatusUpdate(BaseModel):
    status: str
    wp_post_id: Optional[int] = None
    wp_post_status: Optional[str] = None
    draft_url: Optional[str] = None
    edit_url: Optional[str] = None
    error_message: Optional[str] = None


# ---------------------------------------------------------------------------
# Employee-authenticated endpoints (Frontend -> Backend)
# ---------------------------------------------------------------------------

@router.post("/token", summary="Issue a short-lived employee-scoped worker token")
def issue_worker_token(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    raw_token, record = worker_svc.create_worker_token(db, current_employee.id)
    return {
        "worker_token": raw_token,
        "expires_at": record.expires_at.isoformat(),
        "target_url": worker_svc.ALLOWED_TARGET_URL,
    }


@router.post("/token/revoke", summary="Revoke all active worker tokens for current employee")
def revoke_worker_tokens(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    count = worker_svc.revoke_worker_tokens(db, current_employee.id)
    return {"revoked": count}


@router.get("/status", summary="Check if local Playwright worker is online for current employee")
def worker_online_status(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    return {"online": worker_svc.is_worker_online(db, current_employee.id)}


@router.get("/jobs/next", summary="Claim next queued browser job for this employee")
def claim_next_job(
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    job = worker_svc.claim_next_job(db, token.employee_id)
    if not job:
        return {"job": None}
    return {
        "job": {
            "job_id": job.id,
            "target_url": job.target_url,
            "status": job.status,
            "expires_at": job.expires_at.isoformat(),
        }
    }


@router.get("/jobs/latest-completed", summary="Get latest completed HBM browser job for current employee")
def get_latest_completed_job(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    from models.wp_worker import WpBrowserJob
    job = (
        db.query(WpBrowserJob)
        .filter(WpBrowserJob.employee_id == current_employee.id, WpBrowserJob.status == "completed")
        .order_by(WpBrowserJob.updated_at.desc())
        .first()
    )
    if not job:
        return {"job": None}
    payload = None
    if job.draft_payload:
        try:
            payload = json.loads(job.draft_payload)
        except Exception:
            payload = None
    return {
        "job": {
            "job_id": job.id,
            "status": job.status,
            "target_url": job.target_url,
            "wp_post_id": job.wp_post_id,
            "wp_post_status": job.wp_post_status,
            "draft_url": job.draft_url,
            "edit_url": job.edit_url,
            "draft_payload": payload,
        }
    }


@router.get("/jobs/{job_id}", summary="Get browser job status")
def get_job_status(
    job_id: str,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    job = worker_svc.get_job(db, job_id, current_employee.id)
    if not job:
        raise HTTPException(status_code=404, detail="Browser job not found.")
    return {
        "job_id": job.id,
        "status": job.status,
        "target_url": job.target_url,
        "wp_post_id": job.wp_post_id,
        "wp_post_status": job.wp_post_status,
        "draft_url": job.draft_url,
        "edit_url": job.edit_url,
        "error_message": job.error_message,
    }


@router.post("/jobs/{job_id}/cancel", summary="Cancel a pending browser job")
def cancel_browser_job(
    job_id: str,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    job = worker_svc.cancel_job(db, job_id, current_employee.id)
    if not job:
        raise HTTPException(status_code=404, detail="Browser job not found.")
    return {"job_id": job.id, "status": job.status}


@router.post("/jobs/{job_id}/handoff-token", summary="Issue a short-lived, job-scoped one-time handoff token")
def issue_job_handoff_token(
    job_id: str,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    job = worker_svc.get_job(db, job_id, current_employee.id)
    if not job:
        raise HTTPException(status_code=404, detail="Browser job not found.")
    raw_token, record = worker_svc.create_worker_token(db, current_employee.id, ttl_minutes=10)
    return {
        "job_id": job.id,
        "handoff_token": raw_token,
        "expires_at": record.expires_at.isoformat(),
        "target_url": worker_svc.ALLOWED_TARGET_URL,
    }


# ---------------------------------------------------------------------------
# Worker-authenticated endpoints (Local Playwright Worker -> Backend)
# ---------------------------------------------------------------------------

@router.post("/heartbeat", summary="Worker heartbeat")
def worker_heartbeat(token: WpWorkerToken = Depends(_get_worker_token)):
    return {"ok": True, "employee_id": token.employee_id}





@router.get("/jobs/{job_id}/poll", summary="Worker polls job for draft payload or cancellation")
def worker_poll_job(
    job_id: str,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    job = worker_svc.get_job(db, job_id, token.employee_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    payload = None
    if job.draft_payload:
        try:
            payload = json.loads(job.draft_payload)
        except Exception:
            payload = None
    return {
        "job_id": job.id,
        "status": job.status,
        "target_url": job.target_url,
        "draft_payload": payload,
    }


@router.post("/jobs/{job_id}/status", summary="Worker reports job status update")
def worker_update_status(
    job_id: str,
    body: JobStatusUpdate,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    job = worker_svc.update_job_status(
        db=db,
        job_id=job_id,
        employee_id=token.employee_id,
        status=body.status,
        wp_post_id=body.wp_post_id,
        wp_post_status=body.wp_post_status,
        draft_url=body.draft_url,
        edit_url=body.edit_url,
        error_message=body.error_message,
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"job_id": job.id, "status": job.status}
