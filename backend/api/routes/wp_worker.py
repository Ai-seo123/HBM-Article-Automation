import json
from pathlib import Path
from typing import Any, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import Response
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
    featured_media_id: Optional[int] = None
    assigned_categories: Optional[list[dict[str, Any]]] = None
    author_id: Optional[int] = None
    verification: Optional[dict[str, Any]] = None
    qa_checklist: Optional[dict[str, Any]] = None
    qa_status: Optional[str] = None


class JobPreflightUpdate(BaseModel):
    slug_conflicts: Optional[list[dict[str, Any]]] = None
    title_conflicts: Optional[list[dict[str, Any]]] = None
    keyphrase_conflicts: Optional[list[dict[str, Any]]] = None
    wp_authors: Optional[list[dict[str, Any]]] = None
    internal_link_candidates: Optional[list[dict[str, Any]]] = None
    duplicate_check_verified: Optional[bool] = None
    limitations: Optional[list[str]] = None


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
    return {"job": worker_svc.serialize_job_for_dashboard(job)}


@router.get("/jobs/{job_id}", summary="Get browser job status")
def get_job_status(
    job_id: str,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    job = worker_svc.get_job(db, job_id, current_employee.id)
    if not job:
        raise HTTPException(status_code=404, detail="Browser job not found.")
    return worker_svc.serialize_job_for_dashboard(job)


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
    reuse_if_active: bool = False,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    job = worker_svc.get_job(db, job_id, current_employee.id)
    if not job:
        raise HTTPException(status_code=404, detail="Browser job not found.")
    if job.status == "completed":
        raise HTTPException(status_code=409, detail="Browser job is already completed; cannot issue handoff token.")
    if job.status == "cancelled":
        raise HTTPException(status_code=409, detail="Browser job was cancelled; cannot issue handoff token.")
    if reuse_if_active:
        active_tok = worker_svc.get_active_polling_token(db, current_employee.id, job.id)
        if active_tok:
            return {
                "job_id": job.id,
                "handoff_token": None,
                "active_token_reused": True,
                "expires_at": active_tok.expires_at.isoformat(),
                "target_url": worker_svc.ALLOWED_TARGET_URL,
            }
    raw_token, record = worker_svc.create_worker_token(
        db,
        current_employee.id,
        ttl_minutes=10,
        job_id=job.id,
    )
    return {
        "job_id": job.id,
        "handoff_token": raw_token,
        "active_token_reused": False,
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
    if token.job_id and token.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token is not scoped to this job.")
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


@router.get("/jobs/{job_id}/image", summary="Download approved ephemeral featured image binary for upload inside HBM tab")
def worker_get_job_image(
    job_id: str,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    if token.job_id and token.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token is not scoped to this job.")
    job = worker_svc.get_job(db, job_id, token.employee_id)
    if not job or not job.image_blob_path:
        raise HTTPException(status_code=404, detail="Featured image not available for this job.")
    img_path = Path(job.image_blob_path)
    if not img_path.is_file():
        raise HTTPException(status_code=404, detail="Featured image file no longer exists.")
    fi_meta = worker_svc._safe_json_loads(job.featured_image_meta_json, {}) or {}
    content_type = fi_meta.get("content_type") or "image/jpeg"
    return Response(content=img_path.read_bytes(), media_type=content_type)


@router.get("/jobs/{job_id}/inline-images/{index}", summary="Download extracted DOCX inline image binary for upload inside HBM tab")
def worker_get_job_inline_image(
    job_id: str,
    index: int,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    if token.job_id and token.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token is not scoped to this job.")
    job = worker_svc.get_job(db, job_id, token.employee_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    img_path = worker_svc.get_ephemeral_inline_image_path(job.id, index)
    if not img_path:
        raise HTTPException(status_code=404, detail="Inline image not available for this job.")
    payload = worker_svc._safe_json_loads(job.draft_payload, {}) or {}
    inline_list = payload.get("inline_images") or []
    content_type = None
    for item in inline_list:
        if isinstance(item, dict) and item.get("index") == index:
            content_type = item.get("content_type")
            break
    if not content_type:
        ext = img_path.suffix.lstrip(".").lower()
        content_type = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else ("image/gif" if ext == "gif" else "image/jpeg"))
    return Response(content=img_path.read_bytes(), media_type=content_type)


@router.post("/jobs/{job_id}/preflight", summary="Store read-only HBM preflight lookup results")
def worker_record_preflight(
    job_id: str,
    body: JobPreflightUpdate,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    if token.job_id and token.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token is not scoped to this job.")
    job = worker_svc.record_preflight_results(db, job_id, token.employee_id, body.model_dump())
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"job_id": job.id, "ok": True}


@router.post("/jobs/{job_id}/status", summary="Worker reports job status update")
def worker_update_status(
    job_id: str,
    body: JobStatusUpdate,
    token: WpWorkerToken = Depends(_get_worker_token),
    db: Session = Depends(get_db),
):
    if token.job_id and token.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token is not scoped to this job.")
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
        featured_media_id=body.featured_media_id,
        assigned_categories=body.assigned_categories,
        author_id=body.author_id,
        verification=body.verification,
        qa_checklist=body.qa_checklist,
        qa_status=body.qa_status,
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if token.job_id == job_id and job.status in worker_svc.TERMINAL_JOB_STATUSES:
        worker_svc.consume_worker_token(db, token)
    return {"job_id": job.id, "status": job.status}
