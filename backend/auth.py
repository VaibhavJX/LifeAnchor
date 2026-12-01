"""LifeAnchor user authentication and scheduler credential checks."""

import os
from datetime import timedelta
from functools import lru_cache
from secrets import compare_digest, token_urlsafe
from typing import Annotated
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .db import User, get_session_factory, transaction, utc_now


router = APIRouter(prefix="/api/auth")
_bearer = HTTPBearer(auto_error=False)
_service_header = APIKeyHeader(name="X-Service-Token", auto_error=False)
_hasher = PasswordHasher()
_algorithm = "HS256"


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str, headers=None):
        super().__init__(status_code=status, detail=message, headers=headers)
        self.code = code


def _unauthorized() -> ApiError:
    return ApiError(401, "invalid_credentials", "Valid credentials are required.",
                    {"WWW-Authenticate": "Bearer"})


def _jwt_config() -> tuple[str, str, str, int]:
    key = os.getenv("JWT_SECRET", "")
    service_token = os.getenv("INTERNAL_SERVICE_TOKEN", "")
    try:
        minutes = int(os.getenv("JWT_ACCESS_TOKEN_MINUTES", "15"))
    except ValueError:
        minutes = 0
    if (len(key.encode()) < 32 or not 1 <= minutes <= 60
            or (service_token and compare_digest(key.encode(), service_token.encode()))):
        raise ApiError(503, "auth_unavailable", "Authentication is unavailable.")
    issuer = os.getenv("JWT_ISSUER", "lifeanchor")
    audience = os.getenv("JWT_AUDIENCE", "lifeanchor-api")
    if not issuer or not audience:
        raise ApiError(503, "auth_unavailable", "Authentication is unavailable.")
    return key, issuer, audience, minutes * 60


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[EmailStr, Field(max_length=320)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class RegisterRequest(LoginRequest):
    password: Annotated[SecretStr, Field(min_length=12, max_length=128)]


class PublicUser(BaseModel):
    id: UUID
    email: str


class AccessToken(BaseModel):
    user: PublicUser
    access_token: str
    token_type: str = "bearer"
    expires_in: int


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _hasher.hash(token_urlsafe(32))


def _password_matches(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _issue_token(user: User, config: tuple[str, str, str, int]) -> AccessToken:
    key, issuer, audience, lifetime = config
    now = utc_now()
    token = jwt.encode({
        "sub": str(user.id), "iss": issuer, "aud": audience,
        "iat": now, "exp": now + timedelta(seconds=lifetime), "token_use": "access",
    }, key, algorithm=_algorithm)
    return AccessToken(user=PublicUser(id=user.id, email=user.email),
                       access_token=token, expires_in=lifetime)


@router.post("/register", status_code=201, response_model=AccessToken)
def register(item: RegisterRequest) -> AccessToken:
    config = _jwt_config()
    with transaction() as session:
        user = session.scalar(
            insert(User).values(email=item.email, email_normalized=item.email.casefold(),
                                password_hash=_hasher.hash(item.password.get_secret_value()))
            .on_conflict_do_nothing(index_elements=[User.email_normalized]).returning(User)
        )
        if user is None:
            raise ApiError(409, "registration_conflict", "Unable to register this account.")
    return _issue_token(user, config)


@router.post("/login", response_model=AccessToken)
def login(item: LoginRequest) -> AccessToken:
    config = _jwt_config()
    password = item.password.get_secret_value()
    with transaction() as session:
        user = session.scalar(select(User).where(User.email_normalized == item.email.casefold()))
        password_hash = user.password_hash if user and user.is_active else _dummy_hash()
        if not _password_matches(password, password_hash) or not user or not user.is_active:
            raise _unauthorized()
        if _hasher.check_needs_rehash(password_hash):
            user.password_hash = _hasher.hash(password)
    return _issue_token(user, config)


def current_user_id(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> UUID:
    if not credentials or len(request.headers.getlist("authorization")) != 1:
        raise _unauthorized()
    key, issuer, audience, _ = _jwt_config()
    try:
        service_token = os.getenv("INTERNAL_SERVICE_TOKEN", "")
        if (len(credentials.credentials) > 4096
                or (service_token and compare_digest(credentials.credentials.encode(), service_token.encode()))):
            raise ValueError("Invalid token")
        claims = jwt.decode(credentials.credentials, key, algorithms=[_algorithm],
                            issuer=issuer, audience=audience,
                            options={"require": ["sub", "iat", "exp", "iss", "aud", "token_use"]})
        if claims["token_use"] != "access":
            raise ValueError("Wrong token type")
        user_id = UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        raise _unauthorized() from None

    with get_session_factory()() as session:
        if session.scalar(select(User.id).where(User.id == user_id, User.is_active.is_(True))) is None:
            raise _unauthorized()
    return user_id


def require_service_token(
    request: Request,
    supplied: Annotated[str | None, Depends(_service_header)],
) -> None:
    configured = os.getenv("INTERNAL_SERVICE_TOKEN", "").encode()
    jwt_key = os.getenv("JWT_SECRET", "").encode()
    if (not supplied or len(request.headers.getlist("x-service-token")) != 1
            or len(configured) < 32 or compare_digest(configured, jwt_key)
            or not compare_digest(supplied.encode(), configured)):
        raise ApiError(401, "invalid_service_token", "Valid scheduler credentials are required.")


CurrentUser = Annotated[UUID, Depends(current_user_id)]
