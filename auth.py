import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from jose.exceptions import ExpiredSignatureError
from sqlalchemy.orm import Session

from database import get_db
from models import User

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24
BCRYPT_MAX_PASSWORD_BYTES = 72
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")


class PasswordHashError(Exception):
    """Raised when a password cannot be safely hashed."""


class AuthConfigurationError(Exception):
    """Raised when the required JWT signing key is not configured."""


def _password_bytes(password: str) -> bytes:
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string")

    try:
        # bcrypt only uses the first 72 bytes. Truncating bytes explicitly keeps
        # hashing and verification consistent, including for multi-byte UTF-8.
        return password.encode("utf-8")[:BCRYPT_MAX_PASSWORD_BYTES]
    except UnicodeError as exc:
        raise ValueError("Password must be valid UTF-8 text") from exc


def hash_password(password: str) -> str:
    try:
        password_data = _password_bytes(password)
        return bcrypt.hashpw(password_data, bcrypt.gensalt()).decode("ascii")
    except (TypeError, ValueError, UnicodeError) as exc:
        # Do not let crypto-library validation errors escape as unhandled 500s.
        raise PasswordHashError from exc
    except Exception as exc:
        # Protect the request from unexpected failures in the crypto backend.
        logger.exception("Unexpected password hashing failure")
        raise PasswordHashError from exc


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        if not isinstance(hashed_password, str):
            return False
        password_data = _password_bytes(plain_password)
        stored_hash = hashed_password.encode("ascii")
        return bcrypt.checkpw(password_data, stored_hash)
    except (TypeError, ValueError, UnicodeError):
        # A bad or malformed stored hash is treated exactly like bad credentials.
        return False
    except Exception:
        # Catch unexpected backend failures here so login can return a generic 401.
        logger.exception("Unexpected password verification failure")
        return False


def _get_secret_key() -> str:
    secret_key = os.getenv("SECRET_KEY")
    if secret_key is None:
        raise AuthConfigurationError
    try:
        key_bytes = secret_key.encode("utf-8")
    except UnicodeError as exc:
        raise AuthConfigurationError from exc
    if len(key_bytes) < 32:
        raise AuthConfigurationError
    return secret_key


def create_access_token(data: dict[str, Any]) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    try:
        return jwt.encode(to_encode, _get_secret_key(), algorithm=ALGORITHM)
    except AuthConfigurationError:
        raise
    except Exception as exc:
        logger.exception("JWT creation failed")
        raise AuthConfigurationError from exc


def get_current_user(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> User:
    unauthorized_headers = {"WWW-Authenticate": "Bearer"}
    try:
        secret_key = _get_secret_key()
    except AuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured",
        ) from None

    try:
        payload = jwt.decode(token, secret_key, algorithms=[ALGORITHM])
    except ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token has expired",
            headers=unauthorized_headers,
        ) from None
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers=unauthorized_headers,
        ) from None
    except Exception:
        # Malformed token encodings and unexpected JWT backend errors are not
        # exposed to callers; they receive the same safe response as tampering.
        logger.exception("Unexpected JWT validation failure")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers=unauthorized_headers,
        ) from None

    user_email = payload.get("sub")
    if not isinstance(user_email, str) or not user_email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers=unauthorized_headers,
        )

    user = db.query(User).filter(User.email == user_email).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers=unauthorized_headers,
        )
    return user
