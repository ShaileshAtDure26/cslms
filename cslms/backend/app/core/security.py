"""Credentials, tokens and secrets-at-rest primitives."""

from __future__ import annotations

import hashlib
import secrets
import time
from typing import Any
from uuid import UUID

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

_hasher = PasswordHasher()  # Argon2id, library defaults (RFC 9106 profile)
# Pre-computed hash used to equalise timing when the account does not exist.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-password")

PASSWORD_MIN_LENGTH = 12


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_password_policy(password: str, min_length: int = PASSWORD_MIN_LENGTH) -> None:
    min_length = max(min_length, PASSWORD_MIN_LENGTH)      # policy may tighten, never weaken
    if len(password) < min_length:
        raise ValueError(f"password must be at least {min_length} characters")
    if password.lower() == password or password.upper() == password or not any(c.isdigit() for c in password):
        raise ValueError("password must mix upper/lower case letters and digits")


# --- JWT access tokens (AUTH-02) ------------------------------------------

def create_access_token(*, user_id: UUID, org_id: UUID, kind: str, session_family: UUID, mfa: bool) -> tuple[str, int]:
    s = get_settings()
    now = int(time.time())
    claims = {
        "iss": s.jwt_issuer, "sub": str(user_id), "org": str(org_id), "knd": kind,
        "sid": str(session_family), "mfa": mfa, "iat": now, "nbf": now,
        "exp": now + s.access_token_ttl_seconds, "jti": secrets.token_hex(8),
    }
    return jwt.encode(claims, s.jwt_secret.get_secret_value(), algorithm="HS256"), s.access_token_ttl_seconds


def decode_access_token(token: str) -> dict[str, Any]:
    s = get_settings()
    return jwt.decode(
        token, s.jwt_secret.get_secret_value(), algorithms=["HS256"], issuer=s.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "org", "knd", "iss"]},
    )


# --- Opaque refresh tokens: only the SHA-256 is stored -----------------------

def new_opaque_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, sha256_hex(raw)


def sha256_hex(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


# --- Secrets at rest ---------------------------------------------------------

def _fernet() -> Fernet:
    return Fernet(get_settings().data_encryption_key.get_secret_value().encode())


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


# --- TOTP MFA (PORT-01) ------------------------------------------------------

def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="CSLMS")


def verify_totp(secret: str, code: str) -> bool:
    return bool(code) and code.isdigit() and pyotp.TOTP(secret).verify(code, valid_window=1)
