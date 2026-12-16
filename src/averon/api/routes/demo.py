"""Only the bootstrap is public. Demo role selection rotates one opaque credential."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from averon.api.dependencies import CurrentUser
from averon.api.middleware import REVIEWER_ROLES, current_user
from averon.db import demo
from averon.db.pool import get_connection

bootstrap = APIRouter(tags=["Demo"])
router = APIRouter(tags=["Identity"], dependencies=[Depends(current_user)])


class RoleSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["REQUESTER", "MANAGER", "FINANCE"]


@bootstrap.post("/demo/sessions", status_code=201)
async def create_session(request: Request, response: Response) -> dict:
    if not demo.configured():
        raise HTTPException(503, "Demo sessions are disabled.")
    response.headers["Cache-Control"] = "no-store"
    # Use the ASGI peer. Only the server's trusted proxy configuration may change it.
    return await demo.create_session(request.client.host if request.client else "unknown")


@router.get("/me")
async def me(user: CurrentUser, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if not user.demo_session_id:
        return {
            "is_demo": False,
            "user_id": user.id,
            "role": user.role,
            "label": user.role.title(),
            "can_submit": True,
            "can_review": user.role in REVIEWER_ROLES,
            "roles": [],
        }
    async with get_connection() as conn, conn.cursor() as cur:
        return await demo.session_info(cur, user.demo_session_id, user.generation)


@router.post("/demo/role")
async def select_role(body: RoleSelection, user: CurrentUser, response: Response) -> dict:
    if not user.demo_session_id:
        raise HTTPException(403, "Demo session required.")
    response.headers["Cache-Control"] = "no-store"
    return await demo.change_session(user.demo_session_id, user.generation, body.role)


@router.delete("/demo/session", status_code=204)
async def end_session(user: CurrentUser) -> None:
    if not user.demo_session_id:
        raise HTTPException(403, "Demo session required.")
    await demo.change_session(user.demo_session_id, user.generation, None)
