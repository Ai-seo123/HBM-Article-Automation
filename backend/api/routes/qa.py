"""
API routes for Authoritative 10-Category QA Engine.
Strictly read-only with zero WordPress mutations.
"""

from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException, Request, Depends, Header, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.database import get_db
from api.routes.auth import get_current_employee
from models.employee import Employee
import services.qa_engine as qa_engine
import services.qa_hbm_session as qa_hbm_session
import services.site_service as site_service
from services.auth_service import get_session_and_employee
from services.activity_logger import log_activity

router = APIRouter(prefix="/api/qa", tags=["qa-engine"])


class QAHbmSessionCreateRequest(BaseModel):
    site_id: int = Field(..., description="HomeBusinessMag site ID")


class QARunRequest(BaseModel):
    site_id: int = Field(..., description="ID of destination WordPress site in database")
    post_id: int = Field(..., description="WordPress Post ID of draft to audit")
    qa_session_id: Optional[str] = Field(
        default=None,
        description="Read-only HBM QA browser session ID when auditing HomeBusinessMag drafts",
    )
    docx_source: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional source DOCX configuration (none, basecamp, external)",
    )
    client_instructions: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional parsed client instructions (author, tags, overrides)",
    )


def _auth_qa_bearer(
    session_id: str,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing read-only QA bearer token.",
        )
    raw_token = authorization[7:].strip()
    rec = qa_hbm_session.authenticate_bearer(session_id, raw_token)
    if not rec:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired read-only QA session token.",
        )
    return rec


@router.post("/hbm-session", summary="Create a short-lived read-only HBM QA browser session")
def create_hbm_qa_session(
    body: QAHbmSessionCreateRequest,
    current_employee: Employee = Depends(get_current_employee),
):
    site = site_service.get_site(body.site_id)
    if not site:
        raise HTTPException(status_code=404, detail="WordPress destination site not found")
    try:
        return qa_hbm_session.create_session(current_employee.id, site.id, site.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/hbm-session/{qa_session_id}", summary="Poll read-only HBM QA drafts & snapshot status")
def get_hbm_qa_session(
    qa_session_id: str,
    current_employee: Employee = Depends(get_current_employee),
):
    state = qa_hbm_session.get_employee_session_state(qa_session_id, current_employee.id)
    if not state:
        raise HTTPException(status_code=404, detail="Read-only QA session not found or expired.")
    return state


@router.post("/hbm-session/{qa_session_id}/drafts", summary="Submit read-only HBM draft list from Chrome")
def submit_hbm_qa_drafts(
    qa_session_id: str,
    payload: Dict[str, Any],
    authorization: Optional[str] = Header(default=None),
):
    _auth_qa_bearer(qa_session_id, authorization)
    try:
        drafts = qa_hbm_session.store_drafts(qa_session_id, payload.get("drafts"))
        return {"success": True, "count": len(drafts)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/hbm-session/{qa_session_id}/snapshot", summary="Submit read-only HBM draft snapshot from Chrome")
def submit_hbm_qa_snapshot(
    qa_session_id: str,
    payload: Dict[str, Any],
    authorization: Optional[str] = Header(default=None),
):
    _auth_qa_bearer(qa_session_id, authorization)
    try:
        snapshot = qa_hbm_session.store_snapshot(qa_session_id, payload)
        return {"success": True, "post_id": snapshot["post"]["id"]}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/run", summary="Run Authoritative 10-Category Read-Only QA Engine")
async def run_qa_audit(
    request: QARunRequest,
    http_request: Request,
    db: Session = Depends(get_db),
):
    """
    Execute authoritative 10-category read-only QA audit against WordPress draft.
    Zero WordPress writes guaranteed.
    """
    employee = None
    session_id = http_request.cookies.get("espial_session")
    if session_id:
        _, employee = get_session_and_employee(db, session_id)

    site = site_service.get_site(request.site_id)
    if not site:
        raise HTTPException(status_code=404, detail="WordPress destination site not found")

    preloaded_snapshot = None
    if qa_hbm_session.is_hbm_site_url(site.url):
        if not employee:
            raise HTTPException(status_code=401, detail="Authentication required for HomeBusinessMag QA audits.")
        if not request.qa_session_id:
            raise HTTPException(
                status_code=400,
                detail="HomeBusinessMag draft snapshot required. Run the Read-Only HBM QA bookmarklet in Chrome first.",
            )
        preloaded_snapshot = qa_hbm_session.get_snapshot_for_employee(
            request.qa_session_id, employee.id, request.post_id
        )
        if not preloaded_snapshot:
            raise HTTPException(
                status_code=400,
                detail=f"No read-only snapshot captured for Post #{request.post_id}. Copy the One-Time QA Code for Post #{request.post_id} and run the Read-Only HBM QA bookmarklet.",
            )

    try:
        results = await qa_engine.run_comprehensive_qa(
            site_id=request.site_id,
            post_id=request.post_id,
            docx_source=request.docx_source,
            client_instructions=request.client_instructions,
            preloaded_snapshot=preloaded_snapshot,
        )
        is_passed = results.get("status") == "passed"
        log_activity(
            db=db,
            action="qa_audit",
            status="success" if is_passed else "failure",
            employee=employee,
            site_id=request.site_id,
            post_id=request.post_id,
            details={
                "passed": is_passed,
                "score": results.get("score"),
                "total_checks": results.get("total_checks"),
                "passed_checks": results.get("passed_checks"),
                "failed_checks": results.get("failed_checks"),
            },
        )
        return results
    except ValueError as exc:
        log_activity(
            db=db,
            action="qa_audit",
            status="failure",
            employee=employee,
            site_id=request.site_id,
            post_id=request.post_id,
            details={"error": str(exc)},
        )
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        log_activity(
            db=db,
            action="qa_audit",
            status="failure",
            employee=employee,
            site_id=request.site_id,
            post_id=request.post_id,
            details={"error": f"QA audit execution failed: {str(exc)}"},
        )
        raise HTTPException(status_code=500, detail=f"QA audit execution failed: {str(exc)}")
