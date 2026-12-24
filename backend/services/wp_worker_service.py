import hashlib
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session
from core.config import settings
from models.wp_worker import WpWorkerToken, WpBrowserJob

ALLOWED_TARGET_URL = "https://homebusinessmag.com"
ACTIVE_JOB_STATUSES = {"queued", "awaiting_login", "logged_in", "creating_draft"}
TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled", "timeout"}
_LEGACY_WIZARD_SESSIONS_DIR = Path(__file__).resolve().parents[1] / "storage" / "wizard_sessions"
_ALL_STAGE_KEYS = (
    "docx_download",
    "docx_extraction",
    "duplicate_check",
    "gemini_content",
    "seo_metadata",
    "links_processing",
    "yoast_validation",
    "featured_image",
    "wp_draft",
    "qa_verification",
)
_PRE_HANDOFF_STAGE_KEYS = (
    "docx_download",
    "docx_extraction",
    "gemini_content",
    "seo_metadata",
    "links_processing",
    "yoast_validation",
)
_VALID_STAGE_VALUES = {"completed", "failed", "warning", "not_verifiable", "pending", "processing"}

_PHASE2_JOB_COLUMNS = (
    ("basecamp_project_id", "INTEGER"),
    ("basecamp_message_id", "INTEGER"),
    ("basecamp_attachment_id", "VARCHAR(128)"),
    ("article_title", "VARCHAR(500)"),
    ("article_filename", "VARCHAR(500)"),
    ("stage_statuses_json", "TEXT"),
    ("stages_json", "TEXT"),
    ("seo_metadata_json", "TEXT"),
    ("yoast_analysis_json", "TEXT"),
    ("qa_checklist_json", "TEXT"),
    ("qa_status", "VARCHAR(32)"),
    ("author_id", "INTEGER"),
    ("author_name", "VARCHAR(255)"),
    ("expert_name", "VARCHAR(255)"),
    ("expert_credentials", "VARCHAR(500)"),
    ("tags_json", "TEXT"),
    ("requested_categories_json", "TEXT"),
    ("assigned_categories_json", "TEXT"),
    ("featured_media_id", "INTEGER"),
    ("featured_image_meta_json", "TEXT"),
    ("image_blob_path", "VARCHAR(500)"),
    ("preflight_json", "TEXT"),
    ("verification_json", "TEXT"),
)


def _safe_json_loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _derive_legacy_session_id(idempotency_key: Optional[str]) -> Optional[str]:
    """Derive the deterministic wizard session ID from a job idempotency_key."""
    if not idempotency_key:
        return None
    parts = idempotency_key.split(":", 3)
    if len(parts) != 4:
        return None
    _, proj_id, msg_id, att_id = parts
    if not proj_id.isdigit() or not msg_id.isdigit() or not att_id:
        return None
    att_str = str(att_id)
    if len(att_str) > 32 or re.search(r"[^\w\-]", att_str):
        short_hash = hashlib.sha256(att_str.encode("utf-8")).hexdigest()[:16]
        m = re.search(r"Attachment/(\d+)", att_str)
        att_tag = f"{m.group(1)}_{short_hash}" if m else short_hash
    else:
        att_tag = re.sub(r"[^\w\-]", "_", att_str)
    return f"p{proj_id}_m{msg_id}_a{att_tag}"


def _load_matching_legacy_wizard_session(job: WpBrowserJob) -> Optional[dict]:
    """Read-only lookup of a matching pre-Phase-2 wizard session JSON file."""
    session_id = _derive_legacy_session_id(job.idempotency_key)
    if not session_id:
        return None
    session_path = _LEGACY_WIZARD_SESSIONS_DIR / f"{session_id}.json"
    try:
        if os.name == "nt":
            abs_p = os.path.abspath(str(session_path))
            read_path = abs_p if abs_p.startswith("\\\\?\\") else f"\\\\?\\{abs_p}"
        else:
            read_path = str(session_path)
        if not os.path.isfile(read_path):
            return None
        with open(read_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _get_image_tmp_dir() -> Path:
    render_dir = Path(settings.RENDER_DISK_PATH) if settings.RENDER_DISK_PATH else None
    if render_dir and render_dir.is_dir():
        try:
            target = render_dir / "wp_worker_tmp"
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".write_probe"
            probe.write_bytes(b"")
            probe.unlink()
            return target
        except OSError:
            pass
    target = Path(__file__).resolve().parents[1] / "storage" / "wp_worker_tmp"
    target.mkdir(parents=True, exist_ok=True)
    return target


def save_ephemeral_job_image(job_id: str, image_bytes: bytes, ext: str = "jpg") -> str:
    """Persist approved featured image bytes to an ephemeral server file (outside DB JSON)."""
    clean_ext = (ext or "jpg").lstrip(".").lower()
    if clean_ext not in ("jpg", "jpeg", "png", "webp", "gif"):
        clean_ext = "jpg"
    tmp_dir = _get_image_tmp_dir()
    file_path = tmp_dir / f"{job_id}.{clean_ext}"
    file_path.write_bytes(image_bytes)
    return str(file_path)


def save_ephemeral_inline_image(job_id: str, index: int, image_bytes: bytes, ext: str = "jpg") -> str:
    """Persist an extracted DOCX inline image to an ephemeral server file for HBM upload."""
    clean_ext = (ext or "jpg").lstrip(".").lower()
    if clean_ext not in ("jpg", "jpeg", "png", "webp", "gif"):
        clean_ext = "jpg"
    tmp_dir = _get_image_tmp_dir()
    file_path = tmp_dir / f"{job_id}_inline_{index}.{clean_ext}"
    file_path.write_bytes(image_bytes)
    return str(file_path)


def get_ephemeral_inline_image_path(job_id: str, index: int) -> Optional[Path]:
    """Locate an ephemeral inline image file for the given job and index."""
    tmp_dir = _get_image_tmp_dir()
    for ext in ("jpg", "jpeg", "png", "webp", "gif"):
        candidate = tmp_dir / f"{job_id}_inline_{index}.{ext}"
        if candidate.is_file():
            return candidate
    return None


def cleanup_ephemeral_job_image(job: WpBrowserJob) -> None:
    """Delete ephemeral image files and strip base64 from stored draft_payload once terminal."""
    if job.image_blob_path:
        try:
            p = Path(job.image_blob_path)
            if p.is_file():
                p.unlink()
        except Exception:
            pass
        job.image_blob_path = None
    try:
        tmp_dir = _get_image_tmp_dir()
        for inline_p in tmp_dir.glob(f"{job.id}_inline_*"):
            if inline_p.is_file():
                inline_p.unlink()
    except Exception:
        pass
    if job.draft_payload:
        payload = _safe_json_loads(job.draft_payload)
        if isinstance(payload, dict) and isinstance(payload.get("featured_image"), dict) and "base64" in payload["featured_image"]:
            fi_meta = {k: v for k, v in payload["featured_image"].items() if k != "base64"}
            payload["featured_image"] = fi_meta
            job.draft_payload = json.dumps(payload)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _validate_target_url(target_url: str) -> str:
    clean = (target_url or "").strip().rstrip("/").lower()
    if clean != ALLOWED_TARGET_URL:
        raise ValueError(f"Security Violation: Browser worker is restricted to {ALLOWED_TARGET_URL} only.")
    return ALLOWED_TARGET_URL


def ensure_wp_worker_schema(eng) -> None:
    """Safely add Phase 1 & Phase 2 additive columns to existing wp_worker tables."""
    from sqlalchemy import inspect, text
    inspector = inspect(eng)
    table_names = set(inspector.get_table_names())
    stmts = []

    if "wp_worker_tokens" in table_names:
        existing_tok_cols = {c["name"] for c in inspector.get_columns("wp_worker_tokens")}
        if "job_id" not in existing_tok_cols:
            stmts.append("ALTER TABLE wp_worker_tokens ADD COLUMN job_id VARCHAR(64)")
        if "consumed_at" not in existing_tok_cols:
            stmts.append("ALTER TABLE wp_worker_tokens ADD COLUMN consumed_at TIMESTAMP")

    if "wp_browser_jobs" in table_names:
        existing_job_cols = {c["name"] for c in inspector.get_columns("wp_browser_jobs")}
        for col_name, col_type in _PHASE2_JOB_COLUMNS:
            if col_name not in existing_job_cols:
                stmts.append(f"ALTER TABLE wp_browser_jobs ADD COLUMN {col_name} {col_type}")

    if stmts:
        with eng.begin() as conn:
            for stmt in stmts:
                conn.execute(text(stmt))


def create_worker_token(
    db: Session,
    employee_id: int,
    ttl_minutes: int = 120,
    job_id: Optional[str] = None,
) -> tuple[str, WpWorkerToken]:
    """
    Issue a short-lived, revocable, employee-scoped worker token.
    When job_id is supplied, the token is strictly bound to that single job
    and any prior unconsumed/unrevoked handoff tokens for that job are revoked.
    """
    if job_id:
        revoke_job_handoff_tokens(db, employee_id, job_id)
    raw_token = f"hbmw_{secrets.token_urlsafe(32)}"
    record = WpWorkerToken(
        employee_id=employee_id,
        job_id=job_id,
        token_hash=_hash_token(raw_token),
        expires_at=_utcnow() + timedelta(minutes=ttl_minutes),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return raw_token, record


def get_active_polling_token(
    db: Session,
    employee_id: int,
    job_id: str,
    max_idle_seconds: int = 65,
    min_remaining_seconds: int = 90,
) -> Optional[WpWorkerToken]:
    """
    Return an already-active polling token bound to this job if one polled recently
    and still has enough lifetime left to fetch media and complete draft creation.
    """
    now = _utcnow()
    tokens = (
        db.query(WpWorkerToken)
        .filter(
            WpWorkerToken.employee_id == employee_id,
            WpWorkerToken.job_id == job_id,
            WpWorkerToken.revoked_at.is_(None),
            WpWorkerToken.consumed_at.is_(None),
            WpWorkerToken.last_seen_at.isnot(None),
        )
        .order_by(WpWorkerToken.created_at.desc())
        .all()
    )
    for tok in tokens:
        if not tok.is_valid():
            continue
        seen = tok.last_seen_at
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        exp = tok.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if (now - seen).total_seconds() <= max_idle_seconds and (exp - now).total_seconds() >= min_remaining_seconds:
            return tok
    return None


def revoke_job_handoff_tokens(db: Session, employee_id: int, job_id: str) -> int:
    """Revoke any active handoff tokens bound to a specific job."""
    now = _utcnow()
    tokens = (
        db.query(WpWorkerToken)
        .filter(
            WpWorkerToken.employee_id == employee_id,
            WpWorkerToken.job_id == job_id,
            WpWorkerToken.revoked_at.is_(None),
            WpWorkerToken.consumed_at.is_(None),
        )
        .all()
    )
    for t in tokens:
        t.revoked_at = now
    db.commit()
    return len(tokens)


def consume_worker_token(db: Session, token: WpWorkerToken) -> None:
    """Mark a job-scoped one-time handoff token as consumed so it cannot be reused."""
    if token.consumed_at is None:
        token.consumed_at = _utcnow()
        db.commit()
        db.refresh(token)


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


def authenticate_worker_token(
    db: Session,
    raw_token: str,
    expected_job_id: Optional[str] = None,
) -> Optional[WpWorkerToken]:
    """
    Validate a worker bearer token and update its last_seen_at heartbeat.
    If the token is bound to a job_id and expected_job_id is provided, strictly
    reject cross-job use.
    """
    if not raw_token or not raw_token.startswith("hbmw_"):
        return None
    token_hash = _hash_token(raw_token)
    record = db.query(WpWorkerToken).filter(WpWorkerToken.token_hash == token_hash).first()
    if not record or not record.is_valid():
        return None
    if record.job_id and expected_job_id and record.job_id != expected_job_id:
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
        cleanup_ephemeral_job_image(existing)
        existing.status = "queued"
        existing.error_message = None
        existing.draft_payload = None
        existing.stage_statuses_json = None
        existing.stages_json = None
        existing.qa_checklist_json = None
        existing.qa_status = None
        existing.verification_json = None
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
    job.expires_at = _utcnow() + timedelta(minutes=15)
    db.commit()
    db.refresh(job)
    return job


def persist_job_context(
    db: Session,
    job_id: str,
    employee_id: int,
    *,
    basecamp_project_id: Optional[int] = None,
    basecamp_message_id: Optional[int] = None,
    basecamp_attachment_id: Optional[str] = None,
    article_title: Optional[str] = None,
    article_filename: Optional[str] = None,
    stage_statuses: Optional[dict] = None,
    stages: Optional[list[str]] = None,
    seo_metadata: Optional[dict] = None,
    yoast_analysis: Optional[dict] = None,
    qa_checklist: Optional[dict] = None,
    qa_status: Optional[str] = None,
    author_id: Optional[int] = None,
    author_name: Optional[str] = None,
    expert_name: Optional[str] = None,
    expert_credentials: Optional[str] = None,
    tags: Optional[list[str]] = None,
    requested_categories: Optional[dict] = None,
    featured_image_meta: Optional[dict] = None,
    image_blob_path: Optional[str] = None,
) -> Optional[WpBrowserJob]:
    """Persist real workflow context, SEO metadata, and stage statuses on a browser job."""
    job = get_job(db, job_id, employee_id)
    if not job:
        return None
    if job.status == "completed" and job.wp_post_id:
        return job

    if basecamp_project_id is not None:
        job.basecamp_project_id = basecamp_project_id
    if basecamp_message_id is not None:
        job.basecamp_message_id = basecamp_message_id
    if basecamp_attachment_id is not None:
        job.basecamp_attachment_id = str(basecamp_attachment_id)
    if article_title is not None:
        job.article_title = article_title
    if article_filename is not None:
        job.article_filename = article_filename
    if stage_statuses is not None:
        job.stage_statuses_json = json.dumps(stage_statuses)
    if stages is not None:
        job.stages_json = json.dumps(stages)
    if seo_metadata is not None:
        job.seo_metadata_json = json.dumps(seo_metadata)
    if yoast_analysis is not None:
        job.yoast_analysis_json = json.dumps(yoast_analysis)
    if qa_checklist is not None:
        job.qa_checklist_json = json.dumps(qa_checklist)
    if qa_status is not None:
        job.qa_status = qa_status
    if author_id is not None:
        job.author_id = author_id
    if author_name is not None:
        job.author_name = author_name
    if expert_name is not None:
        job.expert_name = expert_name
    if expert_credentials is not None:
        job.expert_credentials = expert_credentials
    if tags is not None:
        job.tags_json = json.dumps(tags)
    if requested_categories is not None:
        job.requested_categories_json = json.dumps(requested_categories)
    if featured_image_meta is not None:
        job.featured_image_meta_json = json.dumps(featured_image_meta)
    if image_blob_path is not None:
        job.image_blob_path = image_blob_path

    db.commit()
    db.refresh(job)
    return job


def record_preflight_results(
    db: Session,
    job_id: str,
    employee_id: int,
    preflight_data: dict,
) -> Optional[WpBrowserJob]:
    """Store read-only HBM preflight lookup results and update duplicate_check honestly."""
    job = get_job(db, job_id, employee_id)
    if not job:
        return None
    job.preflight_json = json.dumps(preflight_data)
    stage_map = _safe_json_loads(job.stage_statuses_json, {}) or {}
    slug_conflicts = preflight_data.get("slug_conflicts") or []
    title_conflicts = preflight_data.get("title_conflicts") or []
    if slug_conflicts or title_conflicts:
        stage_map["duplicate_check"] = "failed"
    elif preflight_data.get("duplicate_check_verified") is True:
        stage_map["duplicate_check"] = "completed"
    else:
        stage_map.setdefault("duplicate_check", "not_verifiable")
    job.stage_statuses_json = json.dumps(stage_map)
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
    featured_media_id: Optional[int] = None,
    assigned_categories: Optional[list] = None,
    author_id: Optional[int] = None,
    verification: Optional[dict] = None,
    qa_checklist: Optional[dict] = None,
    qa_status: Optional[str] = None,
) -> Optional[WpBrowserJob]:
    job = get_job(db, job_id, employee_id)
    if not job:
        return None
    if job.status == "completed" and job.wp_post_id:
        return job
    if status == "logged_in" and job.status == "creating_draft" and job.draft_payload:
        # Preserve creating_draft and payload when bookmarklet restarts after image approval
        return job

    if status == "completed":
        if (wp_post_status or "").lower() != "draft":
            job.status = "failed"
            job.error_message = error_message or f"Security Violation: Expected post status 'draft', got {wp_post_status!r}."
            stage_map = _safe_json_loads(job.stage_statuses_json, {}) or {}
            stage_map["wp_draft"] = "failed"
            job.stage_statuses_json = json.dumps(stage_map)
            cleanup_ephemeral_job_image(job)
            db.commit()
            db.refresh(job)
            return job
        if isinstance(verification, dict) and verification.get("draft_recovery_attempted") and not verification.get("draft_recovery_succeeded"):
            job.status = "failed"
            job.error_message = error_message or "Critical Security Violation: Draft status recovery could not be confirmed."
            stage_map = _safe_json_loads(job.stage_statuses_json, {}) or {}
            stage_map["wp_draft"] = "failed"
            job.stage_statuses_json = json.dumps(stage_map)
            cleanup_ephemeral_job_image(job)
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
    if featured_media_id is not None:
        job.featured_media_id = featured_media_id
    if assigned_categories is not None:
        job.assigned_categories_json = json.dumps(assigned_categories)
    if author_id is not None:
        job.author_id = author_id
    if verification is not None:
        job.verification_json = json.dumps(verification)
    if qa_checklist is not None:
        job.qa_checklist_json = json.dumps(qa_checklist)
    if qa_status is not None:
        job.qa_status = qa_status

    # Update only genuinely verified stage statuses (never blindly mark all done)
    stage_map = _safe_json_loads(job.stage_statuses_json, {}) or {}
    if status == "completed" and (wp_post_status or "").lower() == "draft":
        stage_map["wp_draft"] = "completed"
        featured_verified = True
        if isinstance(verification, dict) and verification.get("featured_media_verified") is False:
            featured_verified = False
        if featured_media_id and featured_verified:
            stage_map["featured_image"] = "completed"
        elif featured_media_id:
            stage_map["featured_image"] = "warning"
        elif stage_map.get("featured_image") == "processing":
            stage_map["featured_image"] = "not_verifiable"
        if qa_status:
            stage_map["qa_verification"] = qa_status.lower()
        elif "qa_verification" not in stage_map:
            stage_map["qa_verification"] = "not_verifiable"
        job.stage_statuses_json = json.dumps(stage_map)
        cleanup_ephemeral_job_image(job)
    elif status in ("failed", "cancelled", "timeout"):
        if status == "failed" and stage_map.get("wp_draft") != "completed":
            stage_map["wp_draft"] = "failed"
            job.stage_statuses_json = json.dumps(stage_map)
        cleanup_ephemeral_job_image(job)

    db.commit()
    db.refresh(job)

    if job.status == "completed" and job.wp_post_id:
        _persist_hbm_workflow_report_if_missing(db, job)

    return job


def _persist_hbm_workflow_report_if_missing(db: Session, job: WpBrowserJob) -> None:
    """Create a WorkflowReport row for a completed HBM job if one doesn't already exist."""
    import logging
    try:
        from models.report import WorkflowReport
        from core.date_utils import normalize_timestamp_to_date
        existing = (
            db.query(WorkflowReport)
            .filter(
                WorkflowReport.wordpress_site_url == ALLOWED_TARGET_URL,
                WorkflowReport.wordpress_post_id == job.wp_post_id,
            )
            .first()
        )
        if existing:
            return
        seo_meta = _safe_json_loads(job.seo_metadata_json, {}) or {}
        req_cats = _safe_json_loads(job.requested_categories_json, {}) or {}
        assigned_cats = _safe_json_loads(job.assigned_categories_json, []) or []
        cat_names = [c.get("name") for c in assigned_cats if isinstance(c, dict) and c.get("name")]
        if not cat_names and req_cats.get("all"):
            cat_names = req_cats["all"]
        primary_cat = cat_names[0] if cat_names else req_cats.get("primary")
        fi_meta = _safe_json_loads(job.featured_image_meta_json, {}) or {}
        _, today_str = normalize_timestamp_to_date(_utcnow())

        report = WorkflowReport(
            date=today_str or _utcnow().strftime("%Y-%m-%d"),
            article_title=job.article_title or "HomeBusinessMag Draft",
            filename=job.article_filename,
            project_id=job.basecamp_project_id,
            message_id=job.basecamp_message_id,
            attachment_id=job.basecamp_attachment_id,
            status="completed",
            wordpress_site_name="HomeBusinessMag",
            wordpress_site_url=ALLOWED_TARGET_URL,
            wordpress_post_id=job.wp_post_id,
            draft_url=job.draft_url,
            edit_url=job.edit_url,
            author=job.author_name,
            primary_category=primary_cat,
            all_categories=json.dumps(cat_names) if cat_names else None,
            focus_keyphrase=seo_meta.get("focus_keyphrase"),
            image_source=fi_meta.get("source"),
            image_source_url=fi_meta.get("source_url"),
            qa_status=job.qa_status or "not_verifiable",
            qa_checklist=job.qa_checklist_json,
            details=json.dumps({
                "job_id": job.id,
                "seo_metadata": seo_meta,
                "stage_statuses": _safe_json_loads(job.stage_statuses_json, {}),
                "verification": _safe_json_loads(job.verification_json, {}),
                "expert_name": job.expert_name,
                "expert_credentials": job.expert_credentials,
                "featured_media_id": job.featured_media_id,
            }),
        )
        db.add(report)
        db.commit()
    except Exception as exc:
        logging.getLogger(__name__).warning("Could not persist HBM WorkflowReport for job %s: %s", job.id, exc)
        db.rollback()


def serialize_job_for_dashboard(job: WpBrowserJob) -> dict:
    """
    Serialize real persisted job fields for Dashboard display and reload restoration.
    Never invents or hardcodes 'completed' / 'PASSED' for unpersisted fields.
    """
    payload = _safe_json_loads(job.draft_payload, {}) or {}
    stage_statuses = _safe_json_loads(job.stage_statuses_json, {}) or {}
    stages = _safe_json_loads(job.stages_json, []) or []
    seo_metadata = _safe_json_loads(job.seo_metadata_json, {}) or {}
    yoast_analysis = _safe_json_loads(job.yoast_analysis_json, None)
    qa_checklist = _safe_json_loads(job.qa_checklist_json, None)
    tags = _safe_json_loads(job.tags_json, []) or []
    requested_categories = _safe_json_loads(job.requested_categories_json, {}) or {}
    assigned_categories = _safe_json_loads(job.assigned_categories_json, []) or []
    featured_image_meta = _safe_json_loads(job.featured_image_meta_json, {}) or {}
    verification = _safe_json_loads(job.verification_json, {}) or {}

    author_name = job.author_name
    article_filename = job.article_filename
    legacy_session = None

    is_legacy_completed = (
        not stage_statuses
        and job.status == "completed"
        and (job.wp_post_status or "").lower() == "draft"
        and bool(job.wp_post_id)
    )
    if is_legacy_completed:
        legacy_session = _load_matching_legacy_wizard_session(job)
        stage_statuses = {k: "not_verifiable" for k in _ALL_STAGE_KEYS}
        stage_statuses["wp_draft"] = "completed"
        if job.featured_media_id:
            stage_statuses["featured_image"] = "completed"
        if job.qa_status:
            stage_statuses["qa_verification"] = job.qa_status.lower()

        if legacy_session:
            ls_stages = legacy_session.get("stage_statuses") if isinstance(legacy_session.get("stage_statuses"), dict) else {}
            for key in _PRE_HANDOFF_STAGE_KEYS:
                val = ls_stages.get(key)
                if val in _VALID_STAGE_VALUES:
                    stage_statuses[key] = val

            dup_dict = legacy_session.get("duplicate_status_dict") if isinstance(legacy_session.get("duplicate_status_dict"), dict) else {}
            dup_data = dup_dict.get("data") if isinstance(dup_dict.get("data"), dict) else {}
            dup_reason = str(dup_data.get("reason") or "").lower()
            if dup_data.get("unchecked") or "skipped" in dup_reason or "browser workflow" in dup_reason:
                stage_statuses["duplicate_check"] = "not_verifiable"
            elif ls_stages.get("duplicate_check") in _VALID_STAGE_VALUES:
                stage_statuses["duplicate_check"] = ls_stages["duplicate_check"]

            if not seo_metadata and isinstance(legacy_session.get("ai_result"), dict):
                ls_ai = legacy_session["ai_result"]
                seo_metadata = {
                    "title": ls_ai.get("title") or payload.get("title") or job.article_title or "",
                    "slug": ls_ai.get("slug") or payload.get("slug") or "",
                    "meta_description": ls_ai.get("meta_description") or payload.get("excerpt") or "",
                    "excerpt": ls_ai.get("excerpt") or payload.get("excerpt") or "",
                    "focus_keyphrase": ls_ai.get("focus_keyphrase") or payload.get("focus_keyphrase") or "",
                    "synonyms": ls_ai.get("synonyms") or payload.get("synonyms") or "",
                    "seo_title": ls_ai.get("seo_title") or payload.get("seo_title") or "",
                }
            if yoast_analysis is None and isinstance(legacy_session.get("yoast_status_dict"), dict):
                yoast_analysis = legacy_session["yoast_status_dict"]
            if not stages and isinstance(legacy_session.get("stages"), list):
                stages = legacy_session["stages"]
            if not author_name and legacy_session.get("author_name"):
                author_name = legacy_session["author_name"]
            if not requested_categories and isinstance(legacy_session.get("category_info"), dict):
                requested_categories = legacy_session["category_info"]
            if not article_filename and isinstance(legacy_session.get("doc_result"), dict):
                article_filename = legacy_session["doc_result"].get("filename")

    # Backwards-compat read-only fallback for legacy rows created before Phase 2
    if not seo_metadata and payload:
        seo_metadata = {
            "title": payload.get("title") or job.article_title or "",
            "slug": payload.get("slug") or "",
            "meta_description": payload.get("excerpt") or "",
            "excerpt": payload.get("excerpt") or "",
            "focus_keyphrase": payload.get("focus_keyphrase") or "",
            "synonyms": payload.get("synonyms") or "",
            "seo_title": payload.get("seo_title") or "",
        }
    if not requested_categories and payload.get("category_primary"):
        requested_categories = {"primary": payload["category_primary"], "featured": False, "all": [payload["category_primary"]]}
    if not featured_image_meta and isinstance(payload.get("featured_image"), dict):
        featured_image_meta = {k: v for k, v in payload["featured_image"].items() if k != "base64"}

    # Ensure payload sent to Dashboard omits raw base64 blob
    safe_payload = None
    if payload:
        safe_payload = dict(payload)
        if isinstance(safe_payload.get("featured_image"), dict) and "base64" in safe_payload["featured_image"]:
            safe_payload["featured_image"] = {k: v for k, v in safe_payload["featured_image"].items() if k != "base64"}

    return {
        "job_id": job.id,
        "status": job.status,
        "target_url": job.target_url,
        "basecamp_project_id": job.basecamp_project_id,
        "basecamp_message_id": job.basecamp_message_id,
        "basecamp_attachment_id": job.basecamp_attachment_id,
        "article_title": job.article_title or payload.get("title") or "",
        "article_filename": article_filename,
        "stage_statuses": stage_statuses,
        "stages": stages,
        "seo_metadata": seo_metadata,
        "yoast_analysis": yoast_analysis,
        "qa_checklist": qa_checklist,
        "qa_status": job.qa_status,
        "author_id": job.author_id,
        "author_name": author_name,
        "expert_name": job.expert_name,
        "expert_credentials": job.expert_credentials,
        "tags": tags,
        "requested_categories": requested_categories,
        "assigned_categories": assigned_categories,
        "featured_media_id": job.featured_media_id,
        "featured_image_meta": featured_image_meta,
        "verification": verification,
        "preflight": _safe_json_loads(job.preflight_json, None),
        "wp_post_id": job.wp_post_id,
        "wp_post_status": job.wp_post_status,
        "draft_url": job.draft_url,
        "edit_url": job.edit_url,
        "error_message": job.error_message,
        "draft_payload": safe_payload,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


def cancel_job(db: Session, job_id: str, employee_id: int) -> Optional[WpBrowserJob]:
    job = get_job(db, job_id, employee_id)
    if not job:
        return None
    if job.status not in TERMINAL_JOB_STATUSES:
        job.status = "cancelled"
        job.error_message = "Cancelled by user."
        cleanup_ephemeral_job_image(job)
        db.commit()
        db.refresh(job)
    revoke_job_handoff_tokens(db, employee_id, job_id)
    return job
