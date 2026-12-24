"""
Ephemeral read-only QA Only session store for HomeBusinessMag.

Security guarantees:
- Completely isolated from wp_browser_jobs / Create Draft workflows.
- Strictly read-only: only accepts draft lists and draft post snapshots fetched via GET in Chrome.
- Validates site origin/domain (https://homebusinessmag.com only), post IDs, and allowed fields.
- Rejects any WordPress cookies, nonces, or auth headers if included in submitted payloads.
- Scopes short-lived tokens per employee and session with constant-time hash comparison.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse

ALLOWED_HBM_HOSTS = frozenset({"homebusinessmag.com", "www.homebusinessmag.com"})
ALLOWED_DRAFT_STATUSES = frozenset({"draft", "auto-draft", "pending", "future", "private", "publish"})
FORBIDDEN_SECRET_KEYS = frozenset({
    "cookie", "cookies", "nonce", "x_wp_nonce", "x-wp-nonce",
    "wpapisettings", "authorization", "app_password", "password",
})

_SESSION_TTL_MINUTES = 20
_MAX_SESSIONS = 100
_LOCK = threading.Lock()
_SESSIONS: dict[str, dict[str, Any]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_hbm_site_url(site_url: Optional[str]) -> bool:
    parsed = urlparse((site_url or "").strip())
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_HBM_HOSTS


def _validate_hbm_or_relative_url(raw_url: Any, field_name: str) -> str:
    if raw_url is None or raw_url == "":
        return ""
    s = str(raw_url).strip()
    if s.startswith("/"):
        return s
    parsed = urlparse(s)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HBM_HOSTS:
        raise ValueError(f"Invalid {field_name}: only https://homebusinessmag.com URLs are allowed.")
    return s


def _assert_no_secret_keys(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_low = str(k).strip().lower()
            if k_low in FORBIDDEN_SECRET_KEYS:
                raise ValueError(f"Rejected forbidden credential/nonce field in QA payload: {path}{k}")
            _assert_no_secret_keys(v, f"{path}{k}.")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_secret_keys(item, f"{path}[{idx}].")


def _cleanup_expired_locked() -> None:
    now = _now()
    expired = [sid for sid, rec in _SESSIONS.items() if rec["expires_at"] <= now]
    for sid in expired:
        _SESSIONS.pop(sid, None)
    if len(_SESSIONS) >= _MAX_SESSIONS:
        oldest = sorted(_SESSIONS.items(), key=lambda kv: kv[1]["created_at"])[: len(_SESSIONS) - _MAX_SESSIONS + 1]
        for sid, _ in oldest:
            _SESSIONS.pop(sid, None)


def create_session(employee_id: int, site_id: int, site_url: str) -> dict[str, Any]:
    if not is_hbm_site_url(site_url):
        raise ValueError("Read-only QA browser sessions are only supported for https://homebusinessmag.com.")
    raw_token = f"hbmqa_{secrets.token_urlsafe(32)}"
    session_id = str(uuid.uuid4())
    now = _now()
    expires_at = now + timedelta(minutes=_SESSION_TTL_MINUTES)

    record = {
        "session_id": session_id,
        "employee_id": int(employee_id),
        "site_id": int(site_id),
        "target_url": "https://homebusinessmag.com",
        "token_hash": _hash_token(raw_token),
        "created_at": now,
        "expires_at": expires_at,
        "drafts": [],
        "drafts_loaded_at": None,
        "snapshots": {},  # post_id (int) -> sanitized snapshot dict
        "last_snapshot_post_id": None,
    }
    with _LOCK:
        _cleanup_expired_locked()
        _SESSIONS[session_id] = record

    return {
        "qa_session_id": session_id,
        "qa_token": raw_token,
        "handoff_code": f"{session_id}|{raw_token}",
        "expires_at": expires_at.isoformat(),
        "target_url": "https://homebusinessmag.com",
    }


def authenticate_bearer(session_id: str, raw_token: str) -> Optional[dict[str, Any]]:
    if not session_id or not raw_token:
        return None
    cand_hash = _hash_token(raw_token.strip())
    with _LOCK:
        rec = _SESSIONS.get(session_id)
        if not rec or rec["expires_at"] <= _now():
            return None
        if not hmac.compare_digest(rec["token_hash"], cand_hash):
            return None
        return rec


def store_drafts(session_id: str, raw_drafts: Any) -> list[dict[str, Any]]:
    _assert_no_secret_keys(raw_drafts)
    if not isinstance(raw_drafts, list):
        raise ValueError("Drafts payload must be a list.")
    if len(raw_drafts) > 50:
        raise ValueError("Drafts payload exceeds maximum allowed size (50).")

    sanitized: list[dict[str, Any]] = []
    for item in raw_drafts:
        if not isinstance(item, dict):
            raise ValueError("Each draft entry must be an object.")
        post_id = item.get("id")
        if not isinstance(post_id, int) or isinstance(post_id, bool) or post_id <= 0:
            raise ValueError("Each draft entry must have a positive integer 'id'.")
        status_val = str(item.get("status") or "draft").strip().lower()
        if status_val not in {"draft", "auto-draft", "pending"}:
            raise ValueError(f"Invalid draft status for Post #{post_id}: {status_val!r}")

        raw_title = item.get("title")
        if isinstance(raw_title, dict):
            title_str = str(raw_title.get("raw") or raw_title.get("rendered") or "")
        else:
            title_str = str(raw_title or "")
        title_clean = html.unescape(title_str).strip() or "Untitled"

        sanitized.append({
            "id": post_id,
            "title": title_clean[:300],
            "slug": str(item.get("slug") or "")[:200],
            "date": str(item.get("date") or "")[:64],
            "modified": str(item.get("modified") or "")[:64],
            "link": _validate_hbm_or_relative_url(item.get("link"), "draft link"),
            "status": status_val,
            "author": item.get("author") if isinstance(item.get("author"), int) and not isinstance(item.get("author"), bool) else None,
            "featured_media": item.get("featured_media") if isinstance(item.get("featured_media"), int) and not isinstance(item.get("featured_media"), bool) else None,
        })

    with _LOCK:
        rec = _SESSIONS.get(session_id)
        if not rec or rec["expires_at"] <= _now():
            raise ValueError("QA session expired or not found.")
        rec["drafts"] = sanitized
        rec["drafts_loaded_at"] = _now().isoformat()
    return sanitized


def store_snapshot(session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    _assert_no_secret_keys(payload)
    if not isinstance(payload, dict):
        raise ValueError("Snapshot payload must be an object.")

    post = payload.get("post")
    if not isinstance(post, dict):
        raise ValueError("Snapshot must include a 'post' object.")

    post_id = post.get("id")
    if not isinstance(post_id, int) or isinstance(post_id, bool) or post_id <= 0:
        raise ValueError("Snapshot 'post.id' must be a positive integer.")

    req_post_id = payload.get("post_id")
    if req_post_id is not None and req_post_id != post_id:
        raise ValueError(f"Snapshot post_id mismatch ({req_post_id} != {post_id}).")

    post_status = str(post.get("status") or "").strip().lower()
    if post_status not in ALLOWED_DRAFT_STATUSES:
        raise ValueError(f"Unsupported post status in snapshot: {post_status!r}.")

    # Normalize & sanitize post fields strictly (whitelist only)
    title_field = post.get("title") if isinstance(post.get("title"), dict) else {"raw": str(post.get("title") or "")}
    content_field = post.get("content") if isinstance(post.get("content"), dict) else {"raw": str(post.get("content") or "")}
    excerpt_field = post.get("excerpt") if isinstance(post.get("excerpt"), dict) else {"raw": str(post.get("excerpt") or "")}
    raw_cats = post.get("categories") if isinstance(post.get("categories"), list) else []
    post_cats = [c for c in raw_cats if isinstance(c, int) and not isinstance(c, bool)]
    raw_tags = post.get("tags") if isinstance(post.get("tags"), list) else []
    raw_meta = post.get("meta") if isinstance(post.get("meta"), dict) else {}

    sanitized_post = {
        "id": post_id,
        "title": {
            "raw": str(title_field.get("raw") or ""),
            "rendered": str(title_field.get("rendered") or ""),
        },
        "content": {
            "raw": str(content_field.get("raw") or ""),
            "rendered": str(content_field.get("rendered") or ""),
        },
        "excerpt": {
            "raw": str(excerpt_field.get("raw") or ""),
            "rendered": str(excerpt_field.get("rendered") or ""),
        },
        "status": post_status,
        "slug": str(post.get("slug") or "")[:200],
        "link": _validate_hbm_or_relative_url(post.get("link"), "post.link"),
        "author": post.get("author") if isinstance(post.get("author"), int) and not isinstance(post.get("author"), bool) else None,
        "featured_media": post.get("featured_media") if isinstance(post.get("featured_media"), int) and not isinstance(post.get("featured_media"), bool) else 0,
        "categories": post_cats,
        "tags": raw_tags,
        "meta": {str(k): v for k, v in raw_meta.items() if str(k).lower() not in FORBIDDEN_SECRET_KEYS},
    }

    # Author data (optional)
    raw_author = payload.get("author_data")
    sanitized_author: dict[str, Any] = {}
    if isinstance(raw_author, dict) and raw_author:
        sanitized_author = {
            "id": raw_author.get("id") if isinstance(raw_author.get("id"), int) else sanitized_post["author"],
            "name": str(raw_author.get("name") or "")[:200],
            "slug": str(raw_author.get("slug") or "")[:200],
        }

    # Media data (optional)
    raw_media = payload.get("media_data")
    sanitized_media: dict[str, Any] = {}
    if isinstance(raw_media, dict) and raw_media:
        md = raw_media.get("media_details") if isinstance(raw_media.get("media_details"), dict) else {}
        cap_obj = raw_media.get("caption") if isinstance(raw_media.get("caption"), dict) else {"rendered": str(raw_media.get("caption") or "")}
        tit_obj = raw_media.get("title") if isinstance(raw_media.get("title"), dict) else {"rendered": str(raw_media.get("title") or "")}
        sanitized_media = {
            "id": raw_media.get("id") if isinstance(raw_media.get("id"), int) else sanitized_post["featured_media"],
            "source_url": _validate_hbm_or_relative_url(raw_media.get("source_url"), "media_data.source_url"),
            "alt_text": str(raw_media.get("alt_text") or "")[:500],
            "title": {"rendered": str(tit_obj.get("rendered") or tit_obj.get("raw") or "")},
            "caption": {"rendered": str(cap_obj.get("rendered") or cap_obj.get("raw") or "")},
            "media_details": {
                "width": md.get("width") if isinstance(md.get("width"), int) else None,
                "height": md.get("height") if isinstance(md.get("height"), int) else None,
                "filesize": md.get("filesize") if isinstance(md.get("filesize"), int) else None,
            },
        }

    # Categories list (optional)
    raw_cats_list = payload.get("categories")
    sanitized_categories: list[dict[str, Any]] = []
    if isinstance(raw_cats_list, list):
        for c in raw_cats_list[:200]:
            if isinstance(c, dict) and isinstance(c.get("id"), int) and c.get("name"):
                sanitized_categories.append({
                    "id": c["id"],
                    "name": html.unescape(str(c["name"]))[:200],
                    "slug": str(c.get("slug") or "")[:200],
                })

    # Duplicate preflight (optional)
    raw_dup = payload.get("duplicate_preflight")
    sanitized_dup: dict[str, Any] = {"unchecked": True, "existing_posts": [], "reason": "Duplicate preflight not provided in snapshot."}
    if isinstance(raw_dup, dict):
        verified = bool(raw_dup.get("verified"))
        conflicts_in = raw_dup.get("conflicting_posts") if isinstance(raw_dup.get("conflicting_posts"), list) else []
        conflicts_out: list[dict[str, Any]] = []
        for cp in conflicts_in[:20]:
            if isinstance(cp, dict) and isinstance(cp.get("id"), int):
                conflicts_out.append({
                    "id": cp["id"],
                    "status": str(cp.get("status") or "")[:32],
                    "title": str(cp.get("title") or "")[:300],
                    "slug": str(cp.get("slug") or "")[:200],
                    "link": _validate_hbm_or_relative_url(cp.get("link"), "duplicate conflict link"),
                })
        sanitized_dup = {
            "unchecked": not verified,
            "existing_posts": conflicts_out,
            "reason": str(raw_dup.get("reason") or "")[:300],
        }

    snapshot = {
        "post": sanitized_post,
        "author_data": sanitized_author,
        "media_data": sanitized_media,
        "categories": sanitized_categories,
        "duplicate_preflight": sanitized_dup,
        "captured_at": _now().isoformat(),
    }

    with _LOCK:
        rec = _SESSIONS.get(session_id)
        if not rec or rec["expires_at"] <= _now():
            raise ValueError("QA session expired or not found.")
        rec["snapshots"][post_id] = snapshot
        rec["last_snapshot_post_id"] = post_id
    return snapshot


def get_employee_session_state(session_id: str, employee_id: int) -> Optional[dict[str, Any]]:
    with _LOCK:
        rec = _SESSIONS.get(session_id)
        if not rec or rec["expires_at"] <= _now():
            return None
        if rec["employee_id"] != int(employee_id):
            return None
        return {
            "qa_session_id": rec["session_id"],
            "site_id": rec["site_id"],
            "drafts": list(rec["drafts"]),
            "drafts_loaded_at": rec["drafts_loaded_at"],
            "snapshot_post_ids": sorted(rec["snapshots"].keys()),
            "last_snapshot_post_id": rec["last_snapshot_post_id"],
            "expires_at": rec["expires_at"].isoformat(),
        }


def get_snapshot_for_employee(session_id: str, employee_id: int, post_id: int) -> Optional[dict[str, Any]]:
    with _LOCK:
        rec = _SESSIONS.get(session_id)
        if not rec or rec["expires_at"] <= _now():
            return None
        if rec["employee_id"] != int(employee_id):
            return None
        return rec["snapshots"].get(int(post_id))
