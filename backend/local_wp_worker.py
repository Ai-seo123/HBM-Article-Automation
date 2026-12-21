"""
Local Playwright WordPress Worker for HBM Article Automation.

Runs on the user's local machine and connects outbound to the Render backend
using an authenticated, short-lived, employee-scoped bearer token.

Security & Privacy Guarantees:
- Launches a completely fresh visible Chromium context per job (no reused cookies/storage).
- Never collects, stores, logs, or transmits WordPress credentials.
- Strictly restricted to https://homebusinessmag.com.
- Always enforces status="draft" and verifies the saved post status is "draft".
- Always closes the browser and destroys temporary state in finally blocks.
"""

import argparse
import logging
import os
import sys
import time
from typing import Optional

import httpx
from playwright.sync_api import sync_playwright

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("local_wp_worker")

ALLOWED_TARGET_URL = "https://homebusinessmag.com"
LOGIN_URL = f"{ALLOWED_TARGET_URL}/wp-login.php"
LOGIN_TIMEOUT_SECONDS = 300
POLL_INTERVAL_SECONDS = 2.0


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _report_status(
    client: httpx.Client,
    backend_url: str,
    token: str,
    job_id: str,
    status: str,
    **kwargs,
) -> None:
    payload = {"status": status, **kwargs}
    try:
        client.post(
            f"{backend_url}/api/wp-worker/jobs/{job_id}/status",
            headers=_headers(token),
            json=payload,
            timeout=10,
        )
    except Exception as exc:
        log.warning("Failed to report status %s for job %s: %s", status, job_id, exc)


def _create_draft_in_browser(page, draft_payload: dict) -> dict:
    """
    Create a WordPress draft using the authenticated browser session's REST nonce.
    Strictly enforces status='draft' and verifies the saved post status.
    """
    # Ensure we are on wp-admin so wpApiSettings.nonce is available
    if "/wp-admin" not in page.url:
        page.goto(f"{ALLOWED_TARGET_URL}/wp-admin/post-new.php", wait_until="domcontentloaded", timeout=30000)

    nonce = page.evaluate("() => (window.wpApiSettings && window.wpApiSettings.nonce) || ''")
    if not nonce:
        page.goto(f"{ALLOWED_TARGET_URL}/wp-admin/post-new.php", wait_until="domcontentloaded", timeout=30000)
        nonce = page.evaluate("() => (window.wpApiSettings && window.wpApiSettings.nonce) || ''")

    if not nonce:
        raise RuntimeError("Could not obtain WordPress REST API nonce from authenticated session.")

    safe_payload = {
        "title": draft_payload.get("title", ""),
        "content": draft_payload.get("content", ""),
        "status": "draft",  # Strictly draft-only
    }
    if draft_payload.get("slug"):
        safe_payload["slug"] = draft_payload["slug"]
    if draft_payload.get("excerpt"):
        safe_payload["excerpt"] = draft_payload["excerpt"]
    if draft_payload.get("categories"):
        safe_payload["categories"] = draft_payload["categories"]
    if draft_payload.get("tags"):
        safe_payload["tags"] = draft_payload["tags"]

    result = page.evaluate(
        """async ({ url, nonce, payload }) => {
            const resp = await fetch(url, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-WP-Nonce': nonce,
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            return { ok: resp.ok, status: resp.status, data };
        }""",
        {
            "url": f"{ALLOWED_TARGET_URL}/wp-json/wp/v2/posts",
            "nonce": nonce,
            "payload": safe_payload,
        },
    )

    if not result.get("ok"):
        raise RuntimeError(f"WordPress draft creation failed (HTTP {result.get('status')}): {result.get('data')}")

    post_data = result.get("data") or {}
    post_id = post_data.get("id")
    post_status = post_data.get("status")
    if post_status != "draft":
        raise RuntimeError(f"Security Violation: Expected saved post status 'draft', got {post_status!r}.")

    return {
        "wp_post_id": post_id,
        "wp_post_status": post_status,
        "draft_url": post_data.get("link") or f"{ALLOWED_TARGET_URL}/?p={post_id}",
        "edit_url": f"{ALLOWED_TARGET_URL}/wp-admin/post.php?post={post_id}&action=edit",
    }


def process_job(client: httpx.Client, backend_url: str, token: str, job: dict) -> None:
    job_id = job["job_id"]
    target_url = (job.get("target_url") or "").strip().rstrip("/").lower()
    if target_url != ALLOWED_TARGET_URL:
        _report_status(
            client, backend_url, token, job_id, "failed",
            error_message=f"Security Violation: Unexpected target_url {target_url!r}.",
        )
        return

    log.info("Starting fresh visible browser session for job %s -> %s", job_id, LOGIN_URL)
    browser = None
    context = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False)
            # Fresh ephemeral context: no cookies, no storage_state, no profile reuse
            context = browser.new_context()
            page = context.new_page()
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)

            log.info("Waiting for manual WordPress login (timeout=%ds)...", LOGIN_TIMEOUT_SECONDS)
            deadline = time.time() + LOGIN_TIMEOUT_SECONDS
            logged_in = False

            while time.time() < deadline:
                # Check cancellation from backend
                poll_resp = client.get(
                    f"{backend_url}/api/wp-worker/jobs/{job_id}/poll",
                    headers=_headers(token),
                    timeout=10,
                )
                if poll_resp.status_code == 200:
                    poll_data = poll_resp.json()
                    if poll_data.get("status") == "cancelled":
                        log.info("Job %s cancelled by user.", job_id)
                        return

                current_url = page.url.lower()
                if current_url.startswith(f"{ALLOWED_TARGET_URL}/wp-admin"):
                    logged_in = True
                    break
                time.sleep(POLL_INTERVAL_SECONDS)

            if not logged_in:
                _report_status(
                    client, backend_url, token, job_id, "timeout",
                    error_message="WordPress login timed out.",
                )
                return

            log.info("WordPress dashboard detected for job %s. Reporting logged_in.", job_id)
            _report_status(client, backend_url, token, job_id, "logged_in")

            # Wait for backend pipeline to attach draft_payload
            draft_payload: Optional[dict] = None
            payload_deadline = time.time() + 300
            while time.time() < payload_deadline:
                poll_resp = client.get(
                    f"{backend_url}/api/wp-worker/jobs/{job_id}/poll",
                    headers=_headers(token),
                    timeout=10,
                )
                if poll_resp.status_code == 200:
                    poll_data = poll_resp.json()
                    if poll_data.get("status") == "cancelled":
                        log.info("Job %s cancelled while waiting for draft payload.", job_id)
                        return
                    if poll_data.get("draft_payload"):
                        draft_payload = poll_data["draft_payload"]
                        break
                time.sleep(POLL_INTERVAL_SECONDS)

            if not draft_payload:
                _report_status(
                    client, backend_url, token, job_id, "timeout",
                    error_message="Timed out waiting for article draft payload.",
                )
                return

            draft_res = _create_draft_in_browser(page, draft_payload)
            _report_status(
                client,
                backend_url,
                token,
                job_id,
                "completed",
                wp_post_id=draft_res["wp_post_id"],
                wp_post_status=draft_res["wp_post_status"],
                draft_url=draft_res["draft_url"],
                edit_url=draft_res["edit_url"],
            )
            log.info("Job %s completed. Draft post_id=%s", job_id, draft_res["wp_post_id"])
    except Exception as exc:
        log.error("Job %s failed: %s", job_id, exc)
        _report_status(client, backend_url, token, job_id, "failed", error_message=str(exc))
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        log.info("Browser session closed and temporary state destroyed for job %s.", job_id)


def run_worker(backend_url: str, token: str) -> None:
    backend_url = backend_url.rstrip("/")
    log.info("Starting local WordPress Playwright worker -> %s", backend_url)
    with httpx.Client() as client:
        while True:
            try:
                hb = client.post(
                    f"{backend_url}/api/wp-worker/heartbeat",
                    headers=_headers(token),
                    timeout=10,
                )
                if hb.status_code == 401:
                    log.error("Worker token rejected (401). Please issue a new token.")
                    sys.exit(1)

                nxt = client.get(
                    f"{backend_url}/api/wp-worker/jobs/next",
                    headers=_headers(token),
                    timeout=10,
                )
                if nxt.status_code == 200:
                    job = (nxt.json() or {}).get("job")
                    if job:
                        process_job(client, backend_url, token, job)
            except Exception as exc:
                log.warning("Worker poll error: %s", exc)
            time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local Playwright WordPress Worker")
    parser.add_argument("--backend-url", default=os.getenv("BACKEND_URL", "http://localhost:8000"))
    parser.add_argument("--token", default=os.getenv("WP_WORKER_TOKEN", ""))
    args = parser.parse_args()
    if not args.token:
        log.error("Missing worker token. Pass --token or set WP_WORKER_TOKEN.")
        sys.exit(1)
    run_worker(args.backend_url, args.token)
