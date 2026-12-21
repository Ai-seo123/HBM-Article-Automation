import hashlib
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session
from models.wp_worker import WpWorkerToken, WpBrowserJob

ALLOWED_TARGET_URL = "https://homebusinessmag.com"
ACTIVE_JOB_STATUSES = {"queued", "awaiting_login", "logged_in", "creating_draft"}
TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled", "timeout"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _validate_target_url(target_url: str) -> str:
    clean = (target_url or "").strip().rstrip("/").lower()
    if clean != ALLOWED_TARGET_URL:
        raise ValueError(f"Security Violation: Browser worker is restricted to {ALLOWED_TARGET_URL} only.")
    return ALLOWED_TARGET_URL


def create_worker_token(db: Session, employee_id: int, ttl_minutes: int = 120) -> tuple[str, WpWorkerToken]:
    """Issue a short-lived, revocable, employee-scoped worker token."""
    raw_token = f"hbmw_{secrets.token_urlsafe(32)}"
    record = WpWorkerToken(
        employee_id=employee_id,
        token_hash=_hash_token(raw_token),
        expires_at=_utcnow() + timedelta(minutes=ttl_minutes),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return raw_token, record


def revoke_worker_tokens(db: Session, employee_id: int) -> int:
    """Revoke all active worker tokens for an employee."""
    now = _utcnow()
    tokens = (
        db.query(WpWorkerToken)
        .filter(WpWorkerToken.employee_id == employee_id, WpWorkerToken.revoked_at.is_(None))
        .all()
    )
    for t in tokens:
        t.revoked_at = now
    db.commit()
    return len(tokens)


def authenticate_worker_token(db: Session, raw_token: str) -> Optional[WpWorkerToken]:
    """Validate a worker bearer token and update its last_seen_at heartbeat."""
    if not raw_token or not raw_token.startswith("hbmw_"):
        return None
    token_hash = _hash_token(raw_token)
    record = db.query(WpWorkerToken).filter(WpWorkerToken.token_hash == token_hash).first()
    if not record or not record.is_valid():
        return None
    record.last_seen_at = _utcnow()
    db.commit()
    return record


def is_worker_online(db: Session, employee_id: int, max_age_seconds: int = 20) -> bool:
    """Return True if an authenticated worker for this employee has heartbeated recently."""
    cutoff = _utcnow() - timedelta(seconds=max_age_seconds)
    tokens = (
        db.query(WpWorkerToken)
        .filter(
            WpWorkerToken.employee_id == employee_id,
            WpWorkerToken.revoked_at.is_(None),
            WpWorkerToken.last_seen_at.isnot(None),
        )
        .all()
    )
    for t in tokens:
        if not t.is_valid():
            continue
        seen = t.last_seen_at
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        if seen >= cutoff:
            return True
    return False


def create_or_get_job(
    db: Session,
    employee_id: int,
    idempotency_key: str,
    target_url: str = ALLOWED_TARGET_URL,
    ttl_minutes: int = 15,
) -> WpBrowserJob:
    """
    Create a persistent browser job or return an existing active/completed job
    for the same idempotency_key to prevent duplicate drafts.
    """
    clean_target = _validate_target_url(target_url)
    existing = db.query(WpBrowserJob).filter(WpBrowserJob.idempotency_key == idempotency_key).first()
    if existing:
        if existing.status in ACTIVE_JOB_STATUSES or existing.status == "completed":
            return existing
        # Reset failed/cancelled/timeout job for retry
        existing.status = "queued"
        existing.error_message = None
        existing.draft_payload = None
        existing.expires_at = _utcnow() + timedelta(minutes=ttl_minutes)
        db.commit()
        db.refresh(existing)
        return existing

    job = WpBrowserJob(
        id=str(uuid.uuid4()),
        employee_id=employee_id,
        idempotency_key=idempotency_key,
        target_url=clean_target,
        status="queued",
        expires_at=_utcnow() + timedelta(minutes=ttl_minutes),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def get_job(db: Session, job_id: str, employee_id: int) -> Optional[WpBrowserJob]:
    return (
        db.query(WpBrowserJob)
        .filter(WpBrowserJob.id == job_id, WpBrowserJob.employee_id == employee_id)
        .first()
    )


def claim_next_job(db: Session, employee_id: int) -> Optional[WpBrowserJob]:
    """Claim the oldest queued job for this employee and move it to awaiting_login."""
    job = (
        db.query(WpBrowserJob)
        .filter(WpBrowserJob.employee_id == employee_id, WpBrowserJob.status == "queued")
        .order_by(WpBrowserJob.created_at.asc())
        .first()
    )
    if not job:
        return None
    job.status = "awaiting_login"
    db.commit()
    db.refresh(job)
    return job


def set_job_draft_payload(db: Session, job_id: str, employee_id: int, payload: dict) -> WpBrowserJob:
    """Attach draft payload to a logged-in job, strictly enforcing status='draft'."""
    job = get_job(db, job_id, employee_id)
    if not job:
        raise ValueError("Browser job not found.")
    if job.status == "completed" and job.wp_post_id:
        return job
    if job.status in ("cancelled", "failed", "timeout"):
        raise ValueError(f"Browser job cannot proceed (status={job.status}).")
    safe_payload = dict(payload)
    safe_payload["status"] = "draft"  # Server-side draft-only enforcement
    job.draft_payload = json.dumps(safe_payload)
    job.status = "creating_draft"
    db.commit()
    db.refresh(job)
    return job


def update_job_status(
    db: Session,
    job_id: str,
    employee_id: int,
    status: str,
    wp_post_id: Optional[int] = None,
    wp_post_status: Optional[str] = None,
    draft_url: Optional[str] = None,
    edit_url: Optional[str] = None,
    error_message: Optional[str] = None,
) -> Optional[WpBrowserJob]:
    job = get_job(db, job_id, employee_id)
    if not job:
        return None

    if status == "completed":
        if (wp_post_status or "").lower() != "draft":
            job.status = "failed"
            job.error_message = f"Security Violation: Expected post status 'draft', got {wp_post_status!r}."
            db.commit()
            db.refresh(job)
            return job

    job.status = status
    if wp_post_id is not None:
        job.wp_post_id = wp_post_id
    if wp_post_status is not None:
        job.wp_post_status = wp_post_status
    if draft_url is not None:
        job.draft_url = draft_url
    if edit_url is not None:
        job.edit_url = edit_url
    if error_message is not None:
        job.error_message = error_message

    db.commit()
    db.refresh(job)
    return job


def cancel_job(db: Session, job_id: str, employee_id: int) -> Optional[WpBrowserJob]:
    job = get_job(db, job_id, employee_id)
    if not job:
        return None
    if job.status not in TERMINAL_JOB_STATUSES:
        job.status = "cancelled"
        job.error_message = "Cancelled by user."
        db.commit()
        db.refresh(job)
    return job
