import logging
import os
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash


logger = logging.getLogger(__name__)
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_LIFETIME = timedelta(minutes=30)
password_hasher = PasswordHash.recommended()


class AuthConfigurationError(Exception):
    pass


def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET_KEY")
    if not secret or len(secret) < 32:
        logger.error(
            "JWT signing secret is missing or too short",
            extra={
                "event": "jwt_configuration_invalid",
                "result": "missing_or_too_short",
            },
        )
        raise AuthConfigurationError(
            "JWT_SECRET_KEY must be configured with at least 32 characters"
        )
    return secret


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


def create_access_token(customer_id: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(customer_id),
            "iat": now,
            "exp": now + ACCESS_TOKEN_LIFETIME,
        },
        _jwt_secret(),
        algorithm=JWT_ALGORITHM,
    )


def get_customer_id_from_token(token: str) -> int:
    payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.isdecimal():
        raise jwt.InvalidTokenError("Invalid token subject")
    return int(subject)
