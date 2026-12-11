"""Routes for login/logout, account management (admin) and permanent AI instructions."""

from datetime import datetime

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    SESSION_COOKIE,
    CurrentUser,
    get_current_account,
    get_staging_session,
    require_admin,
)
from app.core.config import get_settings
from app.db.models import QCUser
from app.services.auth import (
    ROLES,
    AuthError,
    PasswordPolicyError,
    active_admin_count,
    authenticate,
    check_password_policy,
    create_login_session,
    create_user,
    delete_login_session,
    hash_password,
    revoke_user_sessions,
    verify_password,
)
from app.services.instructions import (
    MAX_GLOBAL_INSTRUCTIONS,
    get_global_instructions,
    set_global_instructions,
)

router = APIRouter(prefix="/api", tags=["auth"])


# ------------------------------------------------------------------ schemas


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class AccountOut(BaseModel):
    username: str
    display_name: str
    role: str


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    user_id: int
    username: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    display_name: str = Field(default="", max_length=255)
    password: str = Field(min_length=1, max_length=256)
    role: str = "reviewer"


class UserUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=255)
    role: str | None = None
    is_active: bool | None = None
    new_password: str | None = Field(default=None, max_length=256)


class InstructionsOut(BaseModel):
    text: str
    updated_by: str | None
    updated_at: datetime | None
    max_length: int = MAX_GLOBAL_INSTRUCTIONS


class InstructionsIn(BaseModel):
    text: str = Field(default="", max_length=MAX_GLOBAL_INSTRUCTIONS + 200)


def _user_out(u: QCUser) -> UserOut:
    return UserOut(
        user_id=u.user_id,
        username=u.username,
        display_name=u.display_name,
        role=u.role,
        is_active=u.is_active,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
    )


# ------------------------------------------------------------------ session


@router.post("/auth/login", response_model=AccountOut)
def login(
    payload: LoginIn,
    response: Response,
    session: Session = Depends(get_staging_session),
) -> AccountOut:
    settings = get_settings()
    try:
        user = authenticate(session, payload.username, payload.password)
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    token = create_login_session(session, user, settings)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.auth_session_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )
    return AccountOut(username=user.username, display_name=user.display_name, role=user.role)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    qc_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    session: Session = Depends(get_staging_session),
) -> Response:
    delete_login_session(session, qc_session)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/auth/me", response_model=AccountOut)
def me(account: CurrentUser = Depends(get_current_account)) -> AccountOut:
    return AccountOut(
        username=account.username, display_name=account.display_name, role=account.role
    )


@router.post("/auth/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    payload: ChangePasswordIn,
    account: CurrentUser = Depends(get_current_account),
    session: Session = Depends(get_staging_session),
) -> Response:
    user = session.query(QCUser).filter(QCUser.username == account.username).one()
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Mot de passe actuel incorrect."
        )
    try:
        check_password_policy(payload.new_password)
    except PasswordPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    user.password_hash = hash_password(payload.new_password)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ accounts (admin)


@router.get("/users", response_model=list[UserOut])
def list_users(
    _admin: CurrentUser = Depends(require_admin),
    session: Session = Depends(get_staging_session),
) -> list[UserOut]:
    return [_user_out(u) for u in session.query(QCUser).order_by(QCUser.username).all()]


@router.get("/users/names", response_model=list[str])
def list_user_names(
    _account: CurrentUser = Depends(get_current_account),
    session: Session = Depends(get_staging_session),
) -> list[str]:
    """Active usernames, for batch assignment menus."""
    return [
        u
        for (u,) in session.query(QCUser.username)
        .filter(QCUser.is_active.is_(True))
        .order_by(QCUser.username)
    ]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def add_user(
    payload: UserCreateIn,
    _admin: CurrentUser = Depends(require_admin),
    session: Session = Depends(get_staging_session),
) -> UserOut:
    try:
        user = create_user(
            session, payload.username, payload.password, payload.role, payload.display_name
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return _user_out(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdateIn,
    admin: CurrentUser = Depends(require_admin),
    session: Session = Depends(get_staging_session),
) -> UserOut:
    user = session.get(QCUser, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Utilisateur introuvable")

    removes_admin = (
        user.role == "admin"
        and user.is_active
        and ((payload.role is not None and payload.role != "admin") or payload.is_active is False)
    )
    if removes_admin and active_admin_count(session) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Impossible : il doit rester au moins un administrateur actif.",
        )

    if payload.display_name is not None:
        user.display_name = payload.display_name.strip()
    if payload.role is not None:
        if payload.role not in ROLES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Rôle inconnu."
            )
        user.role = payload.role
    revoke = False
    if payload.is_active is not None:
        user.is_active = payload.is_active
        revoke = revoke or not payload.is_active
    if payload.new_password:
        try:
            check_password_policy(payload.new_password)
        except PasswordPolicyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        user.password_hash = hash_password(payload.new_password)
        revoke = revoke or user.username != admin.username
    if revoke:
        revoke_user_sessions(session, user.user_id)
    session.commit()
    return _user_out(user)


# ------------------------------------------------------------------ permanent AI instructions


@router.get("/settings/ai-instructions", response_model=InstructionsOut)
def read_ai_instructions(
    _account: CurrentUser = Depends(get_current_account),
    session: Session = Depends(get_staging_session),
) -> InstructionsOut:
    row = get_global_instructions(session)
    return InstructionsOut(
        text=row.value if row else "",
        updated_by=row.updated_by if row else None,
        updated_at=row.updated_at if row else None,
    )


@router.put("/settings/ai-instructions", response_model=InstructionsOut)
def write_ai_instructions(
    payload: InstructionsIn,
    account: CurrentUser = Depends(get_current_account),
    session: Session = Depends(get_staging_session),
) -> InstructionsOut:
    """Any logged-in user may edit them; the author and date of the last change are kept."""
    try:
        row = set_global_instructions(session, payload.text, account.username)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return InstructionsOut(text=row.value, updated_by=row.updated_by, updated_at=row.updated_at)
