"""FastAPI Modular Router for Role-Based Auth, Profile Approval, Human Review Decisions, and Corrections Capture (Milestone 6)."""

from pathlib import Path
from typing import Any, Dict, Optional
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from src.config import BASE_DIR
from src.db.sqlite_store import SQLiteStore
from src.profiles.profile_manager import LayoutProfileManager
from src.review.review_service import ReviewService
from src.security.auth import AuthManager

_DB_PATH = BASE_DIR / "data" / "app_state.db"
store = SQLiteStore(_DB_PATH)
auth_manager = AuthManager(store=store)
profile_manager = LayoutProfileManager(store=store)
review_service = ReviewService(store=store)

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str
    password: str
    role: str = "reviewer"


class ReviewDecisionRequest(BaseModel):
    voter_uid: str
    field_name: str
    decision: str
    new_value: Optional[str] = None
    note: str = ""
    voters_xlsx_path: Optional[str] = None


class ApproveProfileRequest(BaseModel):
    version: str
    reviewer: Optional[str] = None


@router.post("/api/auth/login")
async def login(req: LoginRequest):
    sess = auth_manager.authenticate(req.username, req.password)
    if not sess:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    return sess


@router.post("/api/auth/logout")
async def logout(
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    tok = x_auth_token or (authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else "")
    if tok:
        auth_manager.logout(tok)
    return {"status": "logged_out"}


@router.get("/api/auth/me")
async def auth_me(
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    user = auth_manager.require_user("viewer", authorization, x_auth_token)
    return {"user": user, "auth_enforced": auth_manager.enforce}


@router.post("/api/auth/users")
async def create_user_endpoint(
    req: UserCreateRequest,
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    auth_manager.require_user("admin", authorization, x_auth_token)
    auth_manager.create_user(req.username, req.password, req.role)
    return {"status": "created", "username": req.username, "role": req.role}


@router.post("/api/profiles/{profile_id}/approve")
async def approve_profile_endpoint(
    profile_id: str,
    req: ApproveProfileRequest,
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    user = auth_manager.require_user("reviewer", authorization, x_auth_token)
    try:
        prof = profile_manager.approve_profile(profile_id, req.version, reviewer=req.reviewer or user["username"])
        return {"status": "approved", "profile": prof.model_dump()}
    except KeyError:
        raise HTTPException(status_code=404, detail="Layout profile not found.")


@router.post("/api/v2/review/{job_id}/decision")
async def review_decision_endpoint(
    job_id: str,
    req: ReviewDecisionRequest,
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    user = auth_manager.require_user("reviewer", authorization, x_auth_token)
    try:
        res = review_service.apply_cell_decision(
            job_id=job_id,
            voter_uid=req.voter_uid,
            field_name=req.field_name,
            decision=req.decision,
            new_value=req.new_value,
            reviewer=user["username"],
            note=req.note,
            voters_xlsx_path=Path(req.voters_xlsx_path) if req.voters_xlsx_path else None,
        )
        return res
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/v2/review/{job_id}/history")
async def review_history_endpoint(
    job_id: str,
    authorization: Optional[str] = Header(default=None),
    x_auth_token: Optional[str] = Header(default=None),
):
    auth_manager.require_user("viewer", authorization, x_auth_token)
    return {
        "job_id": job_id,
        "audit_history": store.get_audit_history(job_id),
        "voters": store.get_voters(job_id),
    }
