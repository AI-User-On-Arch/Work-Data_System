"""FastAPI application entry point.

Run from the repo root with::

    PYTHONPATH=. uvicorn backend.app.main:app --reload --port 8010
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import ask, audit, auth, db, notifications, query_ai, work
from .config import (
    CompanyConfig,
    ask_enabled,
    load_config,
    stt_enabled,
    workers_see_all_enabled,
)
from .version import app_version

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PUBLIC_API = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
}


def _is_machine_route(method: str, path: str) -> bool:
    """Routes a read-only service token may call (never auth/admin/files)."""
    if method == "GET" and path.startswith("/api/export/"):
        return True
    return path == "/api/query" or path.startswith("/api/query/")


def _is_attachment_upload(method: str, path: str) -> bool:
    parts = path.split("/")
    return (
        method == "POST"
        and len(parts) == 5
        and parts[1] == "api"
        and parts[2] == "items"
        and parts[3] != ""
        and parts[4] == "attachments"
    )


def get_conn(request: Request) -> Iterator[object]:
    conn = db.connect(request.app.state.database_url)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[object, Depends(get_conn)]


def current_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="not authenticated")
    return user


def require_role(*allowed: str):
    def _dependency(user: Annotated[dict[str, Any], Depends(current_user)]) -> dict[str, Any]:
        if user["role"] not in allowed:
            raise HTTPException(status_code=403, detail="forbidden")
        return user

    return _dependency


CurrentUser = Annotated[dict[str, Any], Depends(current_user)]
Editor = Annotated[
    dict[str, Any], Depends(require_role("member", "admin", "manager"))
]
ItemEditor = Annotated[
    dict[str, Any], Depends(require_role("member", "admin", "manager"))
]
AdminUser = Annotated[dict[str, Any], Depends(require_role("admin"))]
# Admin/manager management surfaces: people/teams, assets/archive, work types,
# recurrence rules. Managers always pass team-lead rules like admins (work.py).
ManagerEditor = Annotated[
    dict[str, Any], Depends(require_role("admin", "manager"))
]
TeamEditor = ManagerEditor


def export_access(request: Request) -> None:
    """Allow the read-only service token or an admin session."""
    if getattr(request.state, "machine", False):
        return
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="not authenticated")
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="forbidden")


ExportAccess = Annotated[None, Depends(export_access)]


def query_access(request: Request) -> None:
    """Allow the read-only service token or any signed-in browser session."""
    if getattr(request.state, "machine", False):
        return
    if not getattr(request.state, "user", None):
        raise HTTPException(status_code=401, detail="not authenticated")


QueryAccess = Annotated[None, Depends(query_access)]


def test_access(request: Request) -> dict[str, Any]:
    """Testing routes: 404 when test mode is off, 403 for non-testers."""
    configured = getattr(request.app.state.config, "test_mode", False)
    if not auth.test_mode(configured):
        raise HTTPException(status_code=404, detail="not found")
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="not authenticated")
    if not user.get("is_tester"):
        raise HTTPException(status_code=403, detail="forbidden")
    return user


Tester = Annotated[dict[str, Any], Depends(test_access)]


class ItemCreate(BaseModel):
    type_id: str
    title: str = Field(min_length=1, max_length=200)
    subject: str = ""
    details: str = ""
    owner_id: str | None = None
    team_id: str | None = None
    asset_id: Any = None
    due_on: date | None = None
    priority: str = "normal"
    tags: Any = None
    checklist: list[str] | None = None
    field_values: Any = None
    handoff: Any = None


class ItemUpdate(BaseModel):
    title: str | None = None
    subject: str | None = None
    details: str | None = None
    owner_id: str | None = None
    team_id: str | None = None
    asset_id: Any = None
    due_on: date | None = None
    priority: str | None = None
    tags: Any = None
    field_values: Any = None
    handoff: Any = None
    source_product: Any = None
    source_kind: Any = None
    source_id: Any = None
    source_title: Any = None
    decided_by: Any = None
    decided_at: Any = None
    source_url: Any = None
    context_snapshot: Any = None


class TransitionRequest(BaseModel):
    action: str
    proof_note: str | None = None
    reason: str | None = None


class StepRequest(BaseModel):
    done: bool


class VerifyRequest(BaseModel):
    note: Any = None


class CommentCreate(BaseModel):
    body: Any = None


class PartCreate(BaseModel):
    parts: Any = None
    title: Any = None
    owner_id: Any = None
    team_id: Any = None
    due_on: Any = None
    type_id: Any = None
    checklist: Any = None
    subject: Any = None
    details: Any = None


class DigestRun(BaseModel):
    today: Any = None


class NotificationConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")

    overdue_after_days: Any = None
    repeat_every_days: Any = None
    stop_on_done: Any = None
    webhook_url: Any = None


class TypeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    default_checklist: list[str] = Field(default_factory=list)
    default_recurrence_days: int | None = None
    require_photo: bool = False
    require_signoff: bool = False
    fields: Any = None


class TypeUpdate(BaseModel):
    require_signoff: Any = None


class RuleCreate(BaseModel):
    type_id: str
    title: str = Field(min_length=1, max_length=200)
    subject: str = ""
    details: str = ""
    owner_id: str | None = None
    asset_id: Any = None
    interval_days: int = Field(ge=1, le=3650)
    next_due_on: date
    checklist: list[str] | None = None


class RuleUpdate(BaseModel):
    active: bool


class AssetCreate(BaseModel):
    name: Any = None
    kind: Any = None
    parent_id: Any = None
    active: Any = None


class AssetUpdate(BaseModel):
    name: Any = None
    kind: Any = None
    parent_id: Any = None
    active: Any = None


class SavedViewCreate(BaseModel):
    name: Any = None
    query_params: Any = None


class ConfigImportRequest(BaseModel):
    dry_run: Any = False
    config: Any = None


class BulkRequest(BaseModel):
    ids: Any = None
    changes: Any = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class SwitchRequest(BaseModel):
    user_id: str


class ProfileUpdate(BaseModel):
    name: Any = None


class UserCreate(BaseModel):
    email: str
    name: str
    role: str = "member"
    person_id: str | None = None
    password: str | None = None


class UserUpdate(BaseModel):
    name: str | None = None
    role: str | None = None
    active: bool | None = None
    person_id: str | None = None


class PersonCreate(BaseModel):
    name: str | None = None
    title: str | None = None
    email: str | None = None
    team_id: str | None = None


class PersonUpdate(BaseModel):
    name: str | None = None
    title: str | None = None
    email: str | None = None
    active: bool | None = None
    team_id: str | None = None


class TeamCreate(BaseModel):
    name: Any = None
    lead_id: Any = None
    active: Any = None
    member_ids: Any = None


class TeamUpdate(BaseModel):
    name: Any = None
    lead_id: Any = None
    active: Any = None
    member_ids: Any = None


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _me_payload(row: dict[str, Any]) -> dict[str, Any]:
    body = auth.public_user(row)
    body["is_tester"] = bool(row.get("is_tester"))
    body["impersonating"] = row.get("impersonating")
    return body


def _admin_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "person_id": row["person_id"],
        "active": row["active"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _check_person_link(
    conn: object, person_id: str, *, user_id: str | None = None
) -> None:
    person = conn.execute(
        "SELECT id FROM people WHERE id = %s", (person_id,)
    ).fetchone()
    if not person:
        raise work.WorkError(f"unknown person: {person_id}")


def _is_unique_violation(exc: Exception) -> bool:
    return getattr(exc, "sqlstate", None) == "23505"


def create_app(
    *,
    config: CompanyConfig | None = None,
    database_url: str | None = None,
    app_url: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Work Data", version=app_version)
    app.state.config = config or load_config()
    app.state.database_url = database_url
    app.state.app_url = app_url
    app.state.ask_limiter = ask.RateLimiter(20, 60.0)
    app.state.propose_limiter = ask.RateLimiter(10, 60.0)
    app.state.stt_limiter = ask.RateLimiter(10, 60.0)
    app.state.login_limiter = auth.LoginRateLimiter()

    @app.exception_handler(work.WorkError)
    async def _work_error(request: Request, exc: work.WorkError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.middleware("http")
    async def _auth_guard(request: Request, call_next):
        path = request.url.path
        method = request.method
        if path.startswith("/api/"):
            if method in MUTATING_METHODS:
                origin = request.headers.get("origin")
                expected = (
                    request.app.state.app_url
                    or os.environ.get("APP_URL")
                    or auth.DEFAULT_APP_URL
                )
                if origin is not None and not auth.origin_matches(origin, expected):
                    return JSONResponse(
                        status_code=403, content={"detail": "invalid origin"}
                    )
                body = await request.body()
                content_type = request.headers.get("content-type", "")
                media_type = content_type.split(";")[0].strip().lower()
                if _is_attachment_upload(method, path) or (
                    method == "POST" and path == "/api/stt"
                ):
                    if body and media_type != "multipart/form-data":
                        return JSONResponse(
                            status_code=400,
                            content={"detail": "multipart/form-data required"},
                        )
                elif body and media_type != "application/json":
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "JSON content type required"},
                    )

            if path.startswith("/api/test/") and not auth.test_mode(
                getattr(request.app.state.config, "test_mode", False)
            ):
                return JSONResponse(
                    status_code=404, content={"detail": "not found"}
                )

            if (method, path) not in PUBLIC_API:
                authorization = request.headers.get("authorization")
                bearer = auth.parse_bearer(authorization)
                if _is_machine_route(method, path) and authorization is not None:
                    configured = getattr(
                        request.app.state.config, "export_token", None
                    )
                    if bearer and auth.verify_export_token(bearer, configured):
                        request.state.machine = True
                    else:
                        return JSONResponse(
                            status_code=401, content={"detail": "not authenticated"}
                        )
                else:
                    token = request.cookies.get(auth.COOKIE_NAME)
                    if not token:
                        return JSONResponse(
                            status_code=401, content={"detail": "not authenticated"}
                        )
                    url = request.app.state.database_url

                    def _load() -> tuple[dict[str, Any] | None, str | None]:
                        conn = db.connect(url)
                        try:
                            return auth.lookup_session(conn, token)
                        finally:
                            conn.close()

                    user, session_id = await run_in_threadpool(_load)
                    if not user:
                        return JSONResponse(
                            status_code=401, content={"detail": "not authenticated"}
                        )
                    if not user["active"]:
                        return JSONResponse(
                            status_code=403, content={"detail": "account disabled"}
                        )
                    request.state.user = user
                    request.state.session_id = session_id
        response = await call_next(request)
        if not path.startswith("/api/") and (
            path
            in (
                "/",
                "/styles.css",
                "/sw.js",
                "/manifest.webmanifest",
                "/icon.svg",
            )
            or path.startswith("/dist/")
        ):
            response.headers["Cache-Control"] = "no-cache"
        return response

    # -- auth --------------------------------------------------------------

    @app.post("/api/auth/login")
    def login(
        payload: LoginRequest, request: Request, response: Response, conn: Conn
    ):
        try:
            email = auth.normalize_email(payload.email)
        except auth.AuthError:
            raise HTTPException(
                status_code=401, detail="Invalid email or password"
            ) from None
        client_ip = request.client.host if request.client else "unknown"
        limiter = request.app.state.login_limiter
        max_fails = auth.login_max_fails()
        window_s = auth.login_window_s()
        rate_key = (email, client_ip)
        retry_after = limiter.retry_after(
            rate_key, max_fails=max_fails, window_s=window_s
        )
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="Too many login attempts — try again later",
                headers={"Retry-After": str(retry_after)},
            )
        row = conn.execute(
            "SELECT * FROM users WHERE email = %s", (email,)
        ).fetchone()
        if not row or not auth.verify_password(payload.password, row["password_hash"]):
            limiter.record_failure(rate_key, window_s=window_s)
            raise HTTPException(status_code=401, detail="Invalid email or password")
        if not row["active"]:
            raise HTTPException(status_code=403, detail="account disabled")
        conn.execute("DELETE FROM sessions WHERE expires_at <= now()")
        limiter.reset(rate_key)
        token, _, _ = auth.create_session(conn, row["id"])
        auth.set_session_cookie(
            response, request, token, max_age=int(auth.session_ttl_hours() * 3600)
        )
        return {"user": _me_payload(row)}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response, conn: Conn):
        token = request.cookies.get(auth.COOKIE_NAME)
        if token:
            auth.delete_session_by_token(conn, token)
        auth.clear_session_cookie(response, request)
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(user: CurrentUser):
        return _me_payload(user)

    @app.patch("/api/auth/me")
    def update_me(payload: ProfileUpdate, conn: Conn, user: CurrentUser):
        raw = payload.name
        if not isinstance(raw, str):
            raise HTTPException(
                status_code=400, detail="name must be 1-100 characters"
            )
        try:
            name = auth.validate_name(raw)
        except auth.AuthError as exc:
            raise _bad_request(exc) from None
        if name == user["name"]:
            return _me_payload(user)
        with conn.transaction():
            conn.execute(
                "UPDATE users SET name = %s, updated_at = now() WHERE id = %s",
                (name, user["id"]),
            )
            audit.record(
                conn,
                actor_user_id=user["id"],
                actor_label=user["name"],
                action="user.name_changed",
                entity_kind="user",
                entity_id=user["id"],
                details={
                    "changes": {"name": {"from": user["name"], "to": name}}
                },
            )
        updated = dict(user)
        updated["name"] = name
        return _me_payload(updated)

    @app.post("/api/auth/change-password")
    def change_password(
        payload: ChangePasswordRequest, request: Request, response: Response,
        conn: Conn, user: CurrentUser,
    ):
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
        ).fetchone()
        if not row or not auth.verify_password(
            payload.current_password, row["password_hash"]
        ):
            raise HTTPException(status_code=400, detail="current password is incorrect")
        try:
            new_password = auth.validate_password(payload.new_password)
        except auth.AuthError as exc:
            raise _bad_request(exc) from None
        password_hash = auth.hash_password(new_password)
        with conn.transaction():
            conn.execute(
                "UPDATE users SET password_hash = %s, updated_at = now() WHERE id = %s",
                (password_hash, user["id"]),
            )
            auth.revoke_user_sessions(conn, user["id"])
            audit.record(
                conn,
                actor_user_id=user["id"],
                actor_label=user["name"],
                action="user.password_changed",
                entity_kind="user",
                entity_id=user["id"],
                details={},
            )
        auth.clear_session_cookie(response, request)
        return {"ok": True}

    # -- admin users -------------------------------------------------------

    @app.get("/api/admin/users")
    def admin_list_users(conn: Conn, _: AdminUser):
        rows = conn.execute(
            "SELECT * FROM users ORDER BY created_at ASC, email ASC"
        ).fetchall()
        return {"users": [_admin_user(row) for row in rows]}

    @app.post("/api/admin/users", status_code=201)
    def admin_create_user(payload: UserCreate, conn: Conn, actor: AdminUser):
        try:
            email = auth.normalize_email(payload.email)
            name = auth.validate_name(payload.name)
            role = auth.validate_role(payload.role)
        except auth.AuthError as exc:
            raise _bad_request(exc) from None
        person_id = payload.person_id or None
        generated: str | None = None
        if payload.password:
            try:
                password = auth.validate_password(payload.password)
            except auth.AuthError as exc:
                raise _bad_request(exc) from None
        else:
            generated = auth.generate_password()
            password = generated
        password_hash = auth.hash_password(password)
        try:
            with conn.transaction():
                if conn.execute(
                    "SELECT id FROM users WHERE email = %s", (email,)
                ).fetchone():
                    raise HTTPException(
                        status_code=409, detail="email already exists"
                    )
                if person_id:
                    _check_person_link(conn, person_id)
                user_id = work.new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users
                        (id, email, name, password_hash, role, active, person_id)
                    VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                    """,
                    (user_id, email, name, password_hash, role, person_id),
                )
                audit.record(
                    conn,
                    actor_user_id=actor["id"],
                    actor_label=actor["name"],
                    action="user.created",
                    entity_kind="user",
                    entity_id=user_id,
                    details={
                        "email": email,
                        "name": name,
                        "role": role,
                        "person_id": person_id,
                        "active": True,
                    },
                )
        except Exception as exc:
            if _is_unique_violation(exc):
                raise HTTPException(
                    status_code=409, detail="email or person already in use"
                ) from None
            raise
        row = conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()
        body: dict[str, Any] = {"user": _admin_user(row)}
        if generated is not None:
            body["generated_password"] = generated
        return body

    @app.patch("/api/admin/users/{user_id}")
    def admin_update_user(
        user_id: str, payload: UserUpdate, conn: Conn, actor: AdminUser
    ):
        fields = payload.model_dump(exclude_unset=True)
        try:
            with conn.transaction():
                active_admins = conn.execute(
                    """
                    SELECT id FROM users
                    WHERE role = 'admin' AND active = TRUE
                    ORDER BY id FOR UPDATE
                    """
                ).fetchall()
                target = conn.execute(
                    "SELECT * FROM users WHERE id = %s FOR UPDATE", (user_id,)
                ).fetchone()
                if not target:
                    raise HTTPException(status_code=404, detail="user not found")
                changes: dict[str, Any] = {}
                if "name" in fields:
                    try:
                        changes["name"] = auth.validate_name(fields["name"])
                    except auth.AuthError as exc:
                        raise _bad_request(exc) from None
                if "role" in fields:
                    try:
                        new_role = auth.validate_role(fields["role"])
                    except auth.AuthError as exc:
                        raise _bad_request(exc) from None
                    if new_role != target["role"]:
                        if target["id"] == actor["id"]:
                            raise HTTPException(
                                status_code=409,
                                detail="cannot change your own role",
                            )
                        changes["role"] = new_role
                if "active" in fields:
                    new_active = bool(fields["active"])
                    if new_active != target["active"]:
                        if target["id"] == actor["id"] and not new_active:
                            raise HTTPException(
                                status_code=409,
                                detail="cannot deactivate your own account",
                            )
                        changes["active"] = new_active
                if "person_id" in fields:
                    person_id = fields["person_id"] or None
                    if person_id != target["person_id"]:
                        if person_id:
                            _check_person_link(conn, person_id, user_id=target["id"])
                        changes["person_id"] = person_id
                loses_admin = (
                    target["role"] == "admin"
                    and target["active"]
                    and (
                        changes.get("role", target["role"]) != "admin"
                        or changes.get("active", target["active"]) is False
                    )
                )
                if loses_admin and len(active_admins) <= 1:
                    raise HTTPException(
                        status_code=409,
                        detail="cannot demote or deactivate the last active admin",
                    )
                if changes:
                    sets = ", ".join(f"{key} = %s" for key in changes)
                    values = list(changes.values())
                    try:
                        conn.execute(
                            f"UPDATE users SET {sets}, updated_at = now() "
                            "WHERE id = %s",
                            [*values, user_id],
                        )
                    except Exception as exc:
                        if _is_unique_violation(exc):
                            raise HTTPException(
                                status_code=409,
                                detail="person is already linked to another user",
                            ) from None
                        raise
                    if changes.get("active") is False:
                        auth.revoke_user_sessions(conn, user_id)
                    if "role" in changes:
                        audit.record(
                            conn,
                            actor_user_id=actor["id"],
                            actor_label=actor["name"],
                            action="user.role_changed",
                            entity_kind="user",
                            entity_id=user_id,
                            details={
                                "from": target["role"],
                                "to": changes["role"],
                            },
                        )
                    if "active" in changes:
                        audit.record(
                            conn,
                            actor_user_id=actor["id"],
                            actor_label=actor["name"],
                            action="user.active_changed",
                            entity_kind="user",
                            entity_id=user_id,
                            details={
                                "from": bool(target["active"]),
                                "to": bool(changes["active"]),
                            },
                        )
                    if "name" in changes or "person_id" in changes:
                        delta: dict[str, Any] = {}
                        if "name" in changes:
                            delta["name"] = {
                                "from": target["name"],
                                "to": changes["name"],
                            }
                        if "person_id" in changes:
                            delta["person_id"] = {
                                "from": target["person_id"],
                                "to": changes["person_id"],
                            }
                        audit.record(
                            conn,
                            actor_user_id=actor["id"],
                            actor_label=actor["name"],
                            action="user.updated",
                            entity_kind="user",
                            entity_id=user_id,
                            details={"changes": delta},
                        )
        except HTTPException:
            raise
        row = conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()
        return {"user": _admin_user(row)}

    @app.post("/api/admin/users/{user_id}/reset-password")
    def admin_reset_password(user_id: str, conn: Conn, actor: AdminUser):
        row = conn.execute("SELECT id FROM users WHERE id = %s", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="user not found")
        generated = auth.generate_password()
        password_hash = auth.hash_password(generated)
        with conn.transaction():
            conn.execute(
                "UPDATE users SET password_hash = %s, updated_at = now() WHERE id = %s",
                (password_hash, user_id),
            )
            auth.revoke_user_sessions(conn, user_id)
            audit.record(
                conn,
                actor_user_id=actor["id"],
                actor_label=actor["name"],
                action="user.password_reset",
                entity_kind="user",
                entity_id=user_id,
                details={},
            )
        return {"generated_password": generated}

    @app.get("/api/admin/audit")
    def admin_list_audit(
        conn: Conn,
        _: AdminUser,
        limit: str | None = None,
        offset: str | None = None,
        kind: str | None = None,
        entity_id: str | None = None,
    ):
        return audit.list_audit(
            conn,
            limit=limit,
            offset=offset,
            kind=kind,
            entity_id=entity_id,
        )

    # -- admin people ------------------------------------------------------

    @app.get("/api/admin/people")
    def admin_list_people(request: Request, conn: Conn, user: CurrentUser):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        return {
            "people": work.list_admin_people(conn, visibility=visibility)
        }

    @app.post("/api/admin/people", status_code=201)
    def admin_create_person(payload: PersonCreate, conn: Conn, actor: TeamEditor):
        with conn.transaction():
            person = work.create_person(conn, payload.model_dump())
            audit.record(
                conn,
                actor_user_id=actor["id"],
                actor_label=actor["name"],
                action="person.created",
                entity_kind="person",
                entity_id=person["id"],
                details={
                    "name": person["name"],
                    "title": person["title"],
                    "email": person["email"],
                    "team_id": person["team_id"],
                    "active": person["active"],
                },
            )
        return {"person": person}

    @app.patch("/api/admin/people/{person_id}")
    def admin_update_person(
        person_id: str, payload: PersonUpdate, conn: Conn, actor: TeamEditor
    ):
        fields = payload.model_dump(exclude_unset=True)
        before = conn.execute(
            "SELECT id, name, title, email, active, team_id FROM people"
            " WHERE id = %s",
            (person_id,),
        ).fetchone()
        if not before or not fields:
            return {"person": work.update_person(conn, person_id, fields)}
        with conn.transaction():
            person = work.update_person(conn, person_id, fields)
            action = (
                "person.deactivated"
                if "active" in fields
                and fields.get("active") is False
                and before["active"]
                else "person.updated"
            )
            changes = {
                key: {"from": work._safe(before[key]), "to": person.get(key)}
                for key in ("name", "title", "email", "active", "team_id")
                if key in fields
            }
            audit.record(
                conn,
                actor_user_id=actor["id"],
                actor_label=actor["name"],
                action=action,
                entity_kind="person",
                entity_id=person_id,
                details={"changes": changes},
            )
        return {"person": person}

    # -- admin teams -------------------------------------------------------

    @app.get("/api/admin/teams")
    def admin_list_teams(request: Request, conn: Conn, user: CurrentUser):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        return {"teams": work.list_admin_teams(conn, visibility=visibility)}

    @app.post("/api/admin/teams", status_code=201)
    def admin_create_team(payload: TeamCreate, conn: Conn, actor: TeamEditor):
        data = payload.model_dump()
        with conn.transaction():
            team = work.create_team(conn, data)
            audit.record(
                conn,
                actor_user_id=actor["id"],
                actor_label=actor["name"],
                action="team.created",
                entity_kind="team",
                entity_id=team["id"],
                details={
                    "name": team["name"],
                    "lead_id": team["lead_id"],
                    "active": team["active"],
                    "member_ids": data.get("member_ids") or [],
                },
            )
        return {"team": team}

    @app.patch("/api/admin/teams/{team_id}")
    def admin_update_team(
        team_id: str, payload: TeamUpdate, conn: Conn, actor: TeamEditor
    ):
        fields = payload.model_dump(exclude_unset=True)
        before = conn.execute(
            "SELECT id, name, lead_id, active FROM teams WHERE id = %s",
            (team_id,),
        ).fetchone()
        if not before or not fields:
            return {"team": work.update_team(conn, team_id, fields)}
        old_members = {
            row["id"]
            for row in conn.execute(
                "SELECT id FROM people WHERE team_id = %s", (team_id,)
            ).fetchall()
        }
        with conn.transaction():
            team = work.update_team(conn, team_id, fields)
            if "lead_id" in fields and team.get("lead_id") != before["lead_id"]:
                audit.record(
                    conn,
                    actor_user_id=actor["id"],
                    actor_label=actor["name"],
                    action="team.lead_changed",
                    entity_kind="team",
                    entity_id=team_id,
                    details={
                        "from": before["lead_id"],
                        "to": team.get("lead_id"),
                    },
                )
            if "member_ids" in fields:
                new_members = {
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM people WHERE team_id = %s", (team_id,)
                    ).fetchall()
                }
                audit.record(
                    conn,
                    actor_user_id=actor["id"],
                    actor_label=actor["name"],
                    action="team.members_changed",
                    entity_kind="team",
                    entity_id=team_id,
                    details={
                        "added": sorted(new_members - old_members),
                        "removed": sorted(old_members - new_members),
                    },
                )
            changes: dict[str, Any] = {}
            if "name" in fields and team.get("name") != before["name"]:
                changes["name"] = {
                    "from": before["name"],
                    "to": team.get("name"),
                }
            if "active" in fields and team.get("active") != before["active"]:
                changes["active"] = {
                    "from": before["active"],
                    "to": team.get("active"),
                }
            if changes:
                audit.record(
                    conn,
                    actor_user_id=actor["id"],
                    actor_label=actor["name"],
                    action="team.updated",
                    entity_kind="team",
                    entity_id=team_id,
                    details={"changes": changes},
                )
        return {"team": team}

    # -- basics ------------------------------------------------------------

    @app.get("/api/health")
    def health(request: Request):
        try:
            conn = db.connect(request.app.state.database_url)
            try:
                conn.execute("SELECT 1")
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - report unhealthy instead of crashing
            return JSONResponse(
                status_code=503, content={"status": "error", "detail": str(exc)}
            )
        cfg: CompanyConfig = request.app.state.config
        return {
            "status": "ok",
            "version": app_version,
            "company": cfg.name,
            "config_version": cfg.config_version,
        }

    # -- read-only event export -------------------------------------------

    @app.get("/api/export/events")
    def export_events(
        request: Request,
        conn: Conn,
        _: ExportAccess,
        since_seq: int = 0,
        limit: int = work.EXPORT_DEFAULT_LIMIT,
    ):
        return work.export_events(
            conn, request.app.state.config, since_seq=since_seq, limit=limit
        )

    # -- deterministic read-only query layer --------------------------------

    @app.get("/api/query/items")
    def query_items(
        request: Request,
        conn: Conn,
        _: QueryAccess,
        state: Annotated[list[str] | None, Query()] = None,
        type: str | None = None,
        type_id: str | None = None,
        owner: str | None = None,
        owner_id: str | None = None,
        team: str | None = None,
        team_id: str | None = None,
        queue: str | None = None,
        due_before: str | None = None,
        due_after: str | None = None,
        completed_before: str | None = None,
        completed_after: str | None = None,
        overdue: str | None = None,
        blocked: str | None = None,
        handoff_source_id: str | None = None,
        q: str | None = None,
        limit: str | None = None,
        offset: str | None = None,
        tag: Annotated[list[str] | None, Query()] = None,
        archived: str | None = None,
    ):
        visibility = work.visibility_scope(
            conn, getattr(request.state, "user", None), request.app.state.config
        )
        return work.query_items(
            conn,
            state=state,
            type_id=type or type_id,
            owner_id=owner or owner_id,
            team_id=team or team_id,
            queue=queue,
            due_before=due_before,
            due_after=due_after,
            completed_before=completed_before,
            completed_after=completed_after,
            overdue=overdue,
            blocked=blocked,
            handoff_source_id=handoff_source_id,
            q=q,
            limit=limit,
            offset=offset,
            tag=tag,
            archived=archived,
            visibility=visibility,
        )

    @app.get("/api/query/items/{item_id}")
    def query_item(item_id: str, request: Request, conn: Conn, _: QueryAccess):
        visibility = work.visibility_scope(
            conn, getattr(request.state, "user", None), request.app.state.config
        )
        return work.query_item(conn, item_id, visibility=visibility)

    @app.post("/api/query/ask")
    async def query_ask(request: Request, conn: Conn, _: QueryAccess):
        try:
            raw = await request.json()
        except Exception as exc:  # noqa: BLE001 - malformed JSON is a client error
            raise work.WorkError("invalid JSON body") from exc
        visibility = work.visibility_scope(
            conn, getattr(request.state, "user", None), request.app.state.config
        )
        return await run_in_threadpool(
            query_ai.ask_query,
            conn,
            request.app.state.config,
            payload=raw,
            limiter=request.app.state.ask_limiter,
            client_key="query-ask",
            visibility=visibility,
        )

    @app.get("/api/query/events")
    def query_events(
        request: Request,
        conn: Conn,
        _: QueryAccess,
        since_seq: str | None = None,
        limit: str | None = None,
    ):
        visibility = work.visibility_scope(
            conn, getattr(request.state, "user", None), request.app.state.config
        )
        return work.query_events(
            conn,
            request.app.state.config,
            since_seq=since_seq,
            limit=limit,
            visibility=visibility,
        )

    # -- test mode (tester impersonation) ----------------------------------

    @app.get("/api/test/users")
    def test_list_users(conn: Conn, _: Tester):
        rows = conn.execute(
            """
            SELECT id, name, email, role, is_tester
            FROM users WHERE active = TRUE
            ORDER BY name ASC, email ASC
            """
        ).fetchall()
        return {
            "users": [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "email": row["email"],
                    "role": row["role"],
                    "is_tester": bool(row["is_tester"]),
                }
                for row in rows
            ]
        }

    @app.post("/api/test/switch")
    def test_switch(payload: SwitchRequest, request: Request, conn: Conn, _: Tester):
        owner_id = getattr(request.state, "user", {}).get("owner_id")
        if payload.user_id == owner_id:
            raise HTTPException(
                status_code=400, detail="cannot switch to your own account"
            )
        row = conn.execute(
            "SELECT id, name, email, role, active FROM users WHERE id = %s",
            (payload.user_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="user not found")
        if not row["active"]:
            raise HTTPException(status_code=400, detail="user is not active")
        with conn.transaction():
            conn.execute(
                "UPDATE sessions SET impersonate_user_id = %s WHERE id = %s",
                (row["id"], request.state.session_id),
            )
            actor_id = owner_id or request.state.user.get("id")
            actor_row = conn.execute(
                "SELECT name FROM users WHERE id = %s", (actor_id,)
            ).fetchone()
            actor_label = (
                actor_row["name"]
                if actor_row
                else request.state.user.get("name") or "System"
            )
            audit.record(
                conn,
                actor_user_id=actor_id,
                actor_label=actor_label,
                action="impersonation.switched",
                entity_kind="user",
                entity_id=row["id"],
                details={
                    "email": row["email"],
                    "name": row["name"],
                    "role": row["role"],
                },
            )
        return {
            "ok": True,
            "impersonating": {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"],
                "role": row["role"],
            },
        }

    @app.post("/api/test/return")
    def test_return(request: Request, conn: Conn, _: Tester):
        current = getattr(request.state, "user", None) or {}
        with conn.transaction():
            conn.execute(
                "UPDATE sessions SET impersonate_user_id = NULL WHERE id = %s",
                (request.state.session_id,),
            )
            if current.get("impersonating"):
                target_id = current.get("id")
                actor_id = current.get("owner_id") or target_id
                actor_row = conn.execute(
                    "SELECT name FROM users WHERE id = %s", (actor_id,)
                ).fetchone()
                actor_label = (
                    actor_row["name"] if actor_row else current.get("name") or "System"
                )
                audit.record(
                    conn,
                    actor_user_id=actor_id,
                    actor_label=actor_label,
                    action="impersonation.returned",
                    entity_kind="user",
                    entity_id=target_id,
                    details={
                        "target_user_id": target_id,
                        "returned_to": actor_id,
                    },
                )
        return {"ok": True, "impersonating": None}

    @app.get("/api/config")
    def get_config(request: Request):
        cfg: CompanyConfig = request.app.state.config
        return {
            "test_mode": auth.test_mode(getattr(cfg, "test_mode", False)),
            "ask_enabled": ask_enabled(cfg),
            "stt_enabled": stt_enabled(cfg),
            "workers_see_all": workers_see_all_enabled(cfg),
            "company": cfg.name,
            "slug": cfg.slug,
            "config_version": cfg.config_version,
            "states": list(work.STATES),
            "open_states": list(work.OPEN_STATES),
            "priorities": list(work.PRIORITIES),
            "attachment_max_bytes": work.MAX_ATTACHMENT_BYTES,
            "attachment_max_per_item": work.MAX_ATTACHMENTS_PER_ITEM,
        }

    @app.get("/api/people")
    def people(conn: Conn):
        return {"people": work.list_people(conn)}

    # -- tags / saved views ------------------------------------------------

    @app.get("/api/tags")
    def tags(conn: Conn, _: CurrentUser):
        return work.list_tags(conn)

    @app.get("/api/saved-views")
    def saved_views(conn: Conn, user: CurrentUser):
        return work.list_saved_views(conn, user["id"])

    @app.post("/api/saved-views", status_code=201)
    def create_saved_view(
        payload: SavedViewCreate, conn: Conn, user: CurrentUser
    ):
        return work.create_saved_view(
            conn, user["id"], payload.model_dump()
        )

    @app.delete("/api/saved-views/{view_id}", status_code=204)
    def delete_saved_view(view_id: str, conn: Conn, user: CurrentUser):
        work.delete_saved_view(conn, user["id"], view_id)
        return Response(status_code=204)

    # -- overview / items --------------------------------------------------

    @app.get("/api/overview")
    def overview(
        request: Request,
        conn: Conn,
        user: CurrentUser,
        today: date | None = None,
        owner_id: str | None = None,
        team_id: str | None = None,
        asset_id: str | None = None,
        priority: str | None = None,
    ):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        return work.overview(
            conn,
            today=today,
            owner_id=owner_id or None,
            team_id=team_id or None,
            asset_id=asset_id or None,
            priority=priority or None,
            visibility=visibility,
        )

    @app.get("/api/items")
    def items(
        request: Request,
        conn: Conn,
        user: CurrentUser,
        view: str = "open",
        state: str | None = None,
        type_id: str | None = None,
        owner_id: str | None = None,
        team_id: str | None = None,
        asset_id: str | None = None,
        queue: str | None = None,
        priority: str | None = None,
        q: str | None = None,
        order: str | None = None,
        today: date | None = None,
        limit: int = 50,
        offset: int = 0,
        tag: Annotated[list[str] | None, Query()] = None,
        archived: str | None = None,
    ):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        return work.list_items(
            conn,
            view=view,
            state=state or None,
            type_id=type_id or None,
            owner_id=owner_id or None,
            team_id=team_id or None,
            asset_id=asset_id or None,
            queue=queue or None,
            priority=priority or None,
            q=q,
            order=order or None,
            today=today,
            limit=limit,
            offset=offset,
            tag=tag,
            archived=archived,
            visibility=visibility,
        )

    @app.post("/api/items", status_code=201)
    def create_item(payload: ItemCreate, conn: Conn, user: Editor):
        data = payload.model_dump()
        return work.create_item(
            conn,
            data,
            actor_id=user["person_id"],
            actor_label=user["name"],
        )

    @app.post("/api/items/bulk")
    def bulk_update(payload: BulkRequest, conn: Conn, user: ItemEditor):
        return work.bulk_update_items(
            conn,
            payload.ids,
            payload.changes,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
        )

    @app.get("/api/items/{item_id}")
    def get_item(item_id: str, request: Request, conn: Conn, user: CurrentUser):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        return work.get_item(conn, item_id, visibility=visibility)

    @app.patch("/api/items/{item_id}")
    def update_item(item_id: str, payload: ItemUpdate, conn: Conn, user: ItemEditor):
        fields = payload.model_dump(exclude_unset=True)
        return work.update_item(
            conn,
            item_id,
            fields,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
        )

    @app.post("/api/items/{item_id}/archive")
    def archive_item(item_id: str, conn: Conn, user: TeamEditor):
        return work.archive_item(
            conn,
            item_id,
            archived=True,
            actor_id=user["person_id"],
            actor_label=user["name"],
        )

    @app.post("/api/items/{item_id}/unarchive")
    def unarchive_item(item_id: str, conn: Conn, user: TeamEditor):
        return work.archive_item(
            conn,
            item_id,
            archived=False,
            actor_id=user["person_id"],
            actor_label=user["name"],
        )

    @app.post("/api/items/{item_id}/transition")
    def transition(item_id: str, payload: TransitionRequest, conn: Conn, user: ItemEditor):
        result = work.transition(
            conn,
            item_id,
            payload.action,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
            proof_note=payload.proof_note,
            reason=payload.reason,
        )
        if payload.action == "complete":
            notifications.notify_completed(conn, result)
        return result

    @app.post("/api/items/{item_id}/verify")
    def verify_item(
        item_id: str,
        conn: Conn,
        user: ItemEditor,
        payload: VerifyRequest | None = None,
    ):
        return work.verify_item(
            conn,
            item_id,
            note=payload.note if payload is not None else None,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
            actor_user_id=user["id"],
        )

    @app.post("/api/items/{item_id}/steps/{step_id}")
    def toggle_step(
        item_id: str, step_id: str, payload: StepRequest, conn: Conn, user: ItemEditor
    ):
        return work.set_step(
            conn,
            item_id,
            step_id,
            payload.done,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
        )

    @app.post("/api/items/{item_id}/parts", status_code=201)
    def add_part(
        item_id: str,
        conn: Conn,
        user: CurrentUser,
        payload: PartCreate | None = None,
    ):
        actor = {
            "actor_id": user["person_id"],
            "actor_label": user["name"],
            "actor_role": user["role"],
        }
        if payload is not None and "parts" in payload.model_fields_set:
            return work.create_parts(conn, item_id, payload.parts, **actor)
        fields = payload.model_dump(exclude_unset=True) if payload is not None else {}
        return {
            "item": work.create_part(conn, item_id, fields, **actor)
        }

    @app.post("/api/items/{item_id}/parts/propose")
    def propose_parts(
        item_id: str, request: Request, conn: Conn, user: CurrentUser
    ):
        return ask.propose_split(
            conn,
            request.app.state.config,
            item_id,
            actor_id=user["person_id"],
            actor_label=user["name"],
            actor_role=user["role"],
            limiter=request.app.state.propose_limiter,
            user_id=user["id"],
        )

    # -- notifications -----------------------------------------------------

    @app.get("/api/notifications")
    def list_notifications(
        conn: Conn,
        user: CurrentUser,
        limit: str | None = None,
        offset: str | None = None,
    ):
        return notifications.list_notifications(
            conn, user["id"], limit=limit, offset=offset
        )

    @app.post("/api/notifications/read-all")
    def read_all_notifications(conn: Conn, user: CurrentUser):
        return notifications.mark_all_read(conn, user["id"])

    @app.post("/api/notifications/run-digest")
    def run_notifications_digest(
        conn: Conn,
        _: AdminUser,
        payload: DigestRun | None = None,
        today: str | None = None,
    ):
        raw = payload.today if payload is not None and payload.today is not None else today
        return notifications.run_digest(conn, today=raw)

    @app.post("/api/notifications/{notification_id}/read")
    def read_notification(
        notification_id: str, conn: Conn, user: CurrentUser
    ):
        return notifications.mark_read(conn, user["id"], notification_id)

    @app.get("/api/admin/notifications/config")
    def admin_get_notification_config(conn: Conn, _: AdminUser):
        return {"config": notifications.get_config(conn)}

    @app.patch("/api/admin/notifications/config")
    def admin_update_notification_config(
        payload: NotificationConfigUpdate, conn: Conn, _: AdminUser
    ):
        return {
            "config": notifications.update_config(
                conn, payload.model_dump(exclude_unset=True)
            )
        }

    # -- comments ----------------------------------------------------------

    @app.get("/api/items/{item_id}/comments")
    def list_item_comments(item_id: str, conn: Conn, _: CurrentUser):
        return {"comments": work.list_comments(conn, item_id)}

    @app.post("/api/items/{item_id}/comments", status_code=201)
    def post_item_comment(
        item_id: str, payload: CommentCreate, conn: Conn, user: ItemEditor
    ):
        return {
            "comment": work.create_comment(
                conn,
                item_id,
                payload.body,
                author_id=user["id"],
                author_label=user["name"],
            )
        }

    def _remove_comment(
        conn: Conn, user: dict[str, Any], comment_id: str, item_id: str | None
    ) -> Response:
        work.delete_comment(
            conn,
            comment_id,
            user_id=user["id"],
            role=user["role"],
            item_id=item_id,
        )
        return Response(status_code=204)

    @app.delete("/api/items/{item_id}/comments/{comment_id}", status_code=204)
    def delete_item_comment(
        item_id: str, comment_id: str, conn: Conn, user: CurrentUser
    ):
        return _remove_comment(conn, user, comment_id, item_id)

    @app.delete("/api/comments/{comment_id}", status_code=204)
    def delete_comment_by_id(comment_id: str, conn: Conn, user: CurrentUser):
        return _remove_comment(conn, user, comment_id, None)

    # -- attachments -------------------------------------------------------

    @app.post("/api/items/{item_id}/attachments", status_code=201)
    def upload_attachment(
        item_id: str,
        conn: Conn,
        user: Editor,
        file: Annotated[UploadFile, File()],
        step_id: Annotated[str | None, Form()] = None,
        caption: Annotated[str | None, Form()] = None,
    ):
        data = file.file.read(work.MAX_ATTACHMENT_BYTES + 1)
        return work.add_attachment(
            conn,
            item_id,
            filename=file.filename,
            mime=file.content_type,
            data=data,
            caption=caption,
            step_id=step_id,
            uploaded_by=user["id"],
            actor_id=user["person_id"],
            actor_label=user["name"],
        )

    @app.get("/api/attachments/{attachment_id}/file")
    def attachment_file(
        attachment_id: str, request: Request, conn: Conn, user: CurrentUser
    ):
        visibility = work.visibility_scope(
            conn, user, request.app.state.config
        )
        info = work.get_attachment_file(
            conn, attachment_id, visibility=visibility
        )
        return FileResponse(
            info["path"],
            media_type=info["mime"],
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-cache",
            },
        )

    @app.delete("/api/attachments/{attachment_id}")
    def remove_attachment(attachment_id: str, conn: Conn, user: Editor):
        return work.delete_attachment(
            conn,
            attachment_id,
            actor_id=user["person_id"],
            actor_label=user["name"],
        )

    # -- config export/import ----------------------------------------------

    @app.get("/api/admin/config-export")
    def admin_config_export(
        request: Request, conn: Conn, _: AdminUser
    ):
        doc = work.export_config(conn, request.app.state.config)
        slug = doc["company"]["slug"]
        safe_slug = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in slug
        ).strip("-") or "company"
        return JSONResponse(
            content=doc,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="work-data-{safe_slug}.config.json"'
                )
            },
        )

    @app.post("/api/admin/config-import")
    def admin_config_import(
        payload: ConfigImportRequest, conn: Conn, _: AdminUser
    ):
        if not isinstance(payload.dry_run, bool):
            raise work.WorkError("dry_run must be a boolean")
        return work.import_config(conn, payload.config, dry_run=payload.dry_run)

    # -- work types --------------------------------------------------------

    @app.get("/api/types")
    def types(conn: Conn):
        return {"types": work.list_types(conn)}

    @app.post("/api/types", status_code=201)
    def create_type(payload: TypeCreate, conn: Conn, _: ManagerEditor):
        return work.create_type(
            conn,
            name=payload.name,
            description=payload.description,
            default_checklist=payload.default_checklist,
            default_recurrence_days=payload.default_recurrence_days,
            require_photo=payload.require_photo,
            require_signoff=payload.require_signoff,
            fields=payload.fields,
        )

    @app.patch("/api/types/{type_id}")
    def update_type(
        type_id: str, payload: TypeUpdate, conn: Conn, _: ManagerEditor
    ):
        fields = payload.model_dump(exclude_unset=True)
        return work.update_type(conn, type_id, fields)

    # -- assets ------------------------------------------------------------

    @app.get("/api/assets")
    def assets(
        conn: Conn,
        user: CurrentUser,
        include_inactive: str | None = None,
        today: date | None = None,
    ):
        flag = (include_inactive or "").strip().lower() in ("1", "true", "yes")
        include = flag and user["role"] in ("admin", "manager")
        return work.list_assets(
            conn, include_inactive=include, today=today
        )

    @app.get("/api/assets/{asset_id}")
    def asset_detail(
        asset_id: str,
        conn: Conn,
        _: CurrentUser,
        today: date | None = None,
    ):
        return work.get_asset(conn, asset_id, today=today)

    @app.post("/api/assets", status_code=201)
    def create_asset(payload: AssetCreate, conn: Conn, _: TeamEditor):
        return work.create_asset(conn, payload.model_dump())

    @app.patch("/api/assets/{asset_id}")
    def update_asset(
        asset_id: str, payload: AssetUpdate, conn: Conn, _: TeamEditor
    ):
        fields = payload.model_dump(exclude_unset=True)
        return work.update_asset(conn, asset_id, fields)

    # -- recurrence --------------------------------------------------------

    @app.get("/api/recurrences")
    def recurrences(conn: Conn):
        return {"rules": work.list_rules(conn)}

    @app.post("/api/recurrences", status_code=201)
    def create_rule(payload: RuleCreate, conn: Conn, _: ManagerEditor):
        return work.create_rule(conn, payload.model_dump())

    @app.post("/api/recurrences/run")
    def run_recurrences(conn: Conn, _: Editor, today: date | None = None):
        return work.run_recurrence(conn, today=today)

    @app.patch("/api/recurrences/{rule_id}")
    def update_rule(rule_id: str, payload: RuleUpdate, conn: Conn, _: ManagerEditor):
        return work.set_rule_active(conn, rule_id, payload.active)

    # -- ask ai / context / speech-to-text ---------------------------------

    @app.get("/api/context")
    def context_list(
        conn: Conn,
        _: CurrentUser,
        q: str | None = None,
        limit: str | None = None,
        offset: str | None = None,
    ):
        return ask.list_context(conn, q=q, limit=limit, offset=offset)

    @app.get("/api/context/{context_id}")
    def context_detail(context_id: str, conn: Conn, _: CurrentUser):
        return ask.get_context(conn, context_id)

    @app.delete("/api/admin/context/{context_id}")
    def admin_delete_context(context_id: str, conn: Conn, _: AdminUser):
        return ask.delete_context(conn, context_id)

    @app.post("/api/ask")
    async def ask_endpoint(request: Request, conn: Conn, user: CurrentUser):
        try:
            raw = await request.json()
        except Exception as exc:  # noqa: BLE001 - malformed JSON is a client error
            raise work.WorkError("invalid JSON body") from exc
        return await run_in_threadpool(
            ask.ask_question,
            conn,
            request.app.state.config,
            payload=raw,
            limiter=request.app.state.ask_limiter,
            user_id=user["id"],
        )

    @app.post("/api/stt")
    async def stt_endpoint(
        request: Request,
        user: CurrentUser,
        file: Annotated[UploadFile | None, File()] = None,
    ):
        if not stt_enabled(request.app.state.config):
            raise ask.NotConfigured("Speech-to-text is not configured")
        if file is None:
            raise work.WorkError("audio file is required")
        data = await file.read(ask.STT_MAX_BYTES + 1)
        return await run_in_threadpool(
            ask.transcribe_audio,
            request.app.state.config,
            audio=data,
            filename=file.filename or "audio",
            content_type=file.content_type or "",
            limiter=request.app.state.stt_limiter,
            user_id=user["id"],
        )

    # -- frontend ----------------------------------------------------------

    dist = FRONTEND_DIR / "dist"
    built = (dist / "main.js").exists()
    if dist.exists():
        app.mount("/dist", StaticFiles(directory=dist), name="dist")

    @app.api_route("/", methods=["GET", "HEAD"])
    def index():
        index_html = FRONTEND_DIR / "index.html"
        if not index_html.exists() or not built:
            return JSONResponse(
                status_code=503,
                content={"detail": "frontend not built; run 'make frontend'"},
            )
        return FileResponse(index_html)

    @app.api_route("/styles.css", methods=["GET", "HEAD"])
    def styles():
        css = FRONTEND_DIR / "styles.css"
        if not css.exists():
            return JSONResponse(status_code=404, content={"detail": "no styles yet"})
        return FileResponse(css, media_type="text/css")

    def _public_file(name: str, media_type: str):
        path = FRONTEND_DIR / name
        if not path.exists():
            return JSONResponse(status_code=404, content={"detail": "not found"})
        return FileResponse(path, media_type=media_type)

    @app.api_route("/sw.js", methods=["GET", "HEAD"])
    def service_worker():
        return _public_file("sw.js", "text/javascript")

    @app.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
    def web_manifest():
        return _public_file("manifest.webmanifest", "application/manifest+json")

    @app.api_route("/icon.svg", methods=["GET", "HEAD"])
    def app_icon():
        return _public_file("icon.svg", "image/svg+xml")

    return app


app = create_app()
