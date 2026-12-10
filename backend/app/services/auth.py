"""Local accounts: password hashing, login sessions, roles and first-admin bootstrap."""

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import QCAuthSession, QCUser, utc_now

logger = get_logger(__name__)

ROLES = ("admin", "reviewer")
MIN_PASSWORD_LENGTH = 8
_PBKDF2_ITERATIONS = 260_000

# Brute-force guard: after 5 failures a username is blocked for 5 minutes (per process)
_MAX_FAILURES = 5
_LOCK_SECONDS = 300
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class CurrentUser:
    username: str
    role: str
    display_name: str = ""

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class AuthError(Exception):
    """Login refused (wrong credentials, inactive account, too many attempts)."""


class PasswordPolicyError(ValueError):
    pass


# ------------------------------------------------------------------ passwords


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        expected = base64.b64decode(digest_b64)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LENGTH} caractères."
        )


def normalize_username(username: str) -> str:
    cleaned = username.strip().lower()
    if not cleaned or len(cleaned) > 128 or any(c.isspace() for c in cleaned):
        raise ValueError("Identifiant invalide (sans espace, 128 caractères maximum).")
    return cleaned


# ------------------------------------------------------------------ sessions


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _is_locked_out(username: str) -> bool:
    now = time.monotonic()
    with _failures_lock:
        recent = [t for t in _failures.get(username, []) if now - t < _LOCK_SECONDS]
        _failures[username] = recent
        return len(recent) >= _MAX_FAILURES


def _record_failure(username: str) -> None:
    with _failures_lock:
        _failures.setdefault(username, []).append(time.monotonic())


def reset_login_failures() -> None:
    with _failures_lock:
        _failures.clear()


def authenticate(session: Session, username: str, password: str) -> QCUser:
    key = username.strip().lower()
    if _is_locked_out(key):
        raise AuthError("Trop de tentatives échouées. Réessayez dans quelques minutes.")
    user = session.query(QCUser).filter(QCUser.username == key).one_or_none()
    # Always run the hash so response time does not reveal whether the account exists
    stored = user.password_hash if user else hash_password(secrets.token_hex(8))
    if not verify_password(password, stored) or user is None or not user.is_active:
        _record_failure(key)
        logger.warning("login_failed", username=key)
        raise AuthError("Identifiant ou mot de passe incorrect.")
    with _failures_lock:
        _failures.pop(key, None)
    return user


def create_login_session(session: Session, user: QCUser, settings: Settings) -> str:
    token = secrets.token_urlsafe(32)
    now = utc_now()
    session.add(
        QCAuthSession(
            token_hash=_token_hash(token),
            user_id=user.user_id,
            created_at=now,
            expires_at=now + timedelta(hours=settings.auth_session_hours),
        )
    )
    user.last_login_at = now
    # Housekeeping: drop expired sessions
    session.query(QCAuthSession).filter(QCAuthSession.expires_at < now).delete(
        synchronize_session=False
    )
    session.commit()
    logger.info("login_succeeded", username=user.username)
    return token


def resolve_session(session: Session, token: str | None) -> CurrentUser | None:
    if not token:
        return None
    row = (
        session.query(QCAuthSession, QCUser)
        .join(QCUser, QCUser.user_id == QCAuthSession.user_id)
        .filter(QCAuthSession.token_hash == _token_hash(token))
        .one_or_none()
    )
    if row is None:
        return None
    auth_session, user = row
    if auth_session.expires_at < utc_now() or not user.is_active:
        return None
    return CurrentUser(username=user.username, role=user.role, display_name=user.display_name)


def delete_login_session(session: Session, token: str | None) -> None:
    if token:
        session.query(QCAuthSession).filter(QCAuthSession.token_hash == _token_hash(token)).delete(
            synchronize_session=False
        )
        session.commit()


def revoke_user_sessions(session: Session, user_id: int) -> None:
    session.query(QCAuthSession).filter(QCAuthSession.user_id == user_id).delete(
        synchronize_session=False
    )


# ------------------------------------------------------------------ accounts


def create_user(
    session: Session,
    username: str,
    password: str,
    role: str = "reviewer",
    display_name: str = "",
) -> QCUser:
    key = normalize_username(username)
    if role not in ROLES:
        raise ValueError("Rôle inconnu.")
    check_password_policy(password)
    if session.query(QCUser).filter(QCUser.username == key).first() is not None:
        raise ValueError(f"L'identifiant « {key} » existe déjà.")
    user = QCUser(
        username=key,
        display_name=display_name.strip()[:255],
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    session.add(user)
    session.commit()
    return user


def active_admin_count(session: Session) -> int:
    return (
        session.query(func.count(QCUser.user_id))
        .filter(QCUser.role == "admin", QCUser.is_active.is_(True))
        .scalar()
        or 0
    )


def bootstrap_first_admin(session: Session, settings: Settings) -> str | None:
    """Create the first administrator from QC_ADMIN_USERNAME / QC_ADMIN_PASSWORD if no account exists."""
    if session.query(func.count(QCUser.user_id)).scalar():
        return None
    if not settings.qc_admin_username or not settings.qc_admin_password:
        logger.warning(
            "no_user_account",
            hint="Définissez QC_ADMIN_USERNAME et QC_ADMIN_PASSWORD dans .env pour créer le premier administrateur.",
        )
        return None
    user = create_user(
        session,
        settings.qc_admin_username,
        settings.qc_admin_password,
        role="admin",
        display_name="Administrateur",
    )
    logger.warning("first_admin_created", username=user.username)
    return user.username
