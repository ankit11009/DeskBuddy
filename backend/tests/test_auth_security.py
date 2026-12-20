from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.core.config import Settings
from app.main import create_app


def test_password_hashing_and_refresh_token_entropy() -> None:
    password = "test-password-123"
    hashed = hash_password(password)
    assert hashed.startswith("$argon2id$")
    assert password not in hashed
    assert verify_password(hashed, password)
    assert not verify_password(hashed, "wrong")
    token = new_refresh_token()
    assert len(token) >= 64
    assert token not in hash_refresh_token(token)


def test_access_token_claims_and_invalid_tokens() -> None:
    settings = Settings()
    user_id = uuid4()
    assert decode_access_token(create_access_token(user_id, settings), settings) == user_id
    for token in (
        "invalid",
        jwt.encode(
            {
                "sub": str(user_id),
                "iat": datetime.now(UTC) - timedelta(hours=1),
                "exp": datetime.now(UTC) - timedelta(minutes=1),
                "type": "access",
            },
            settings.jwt_secret,
            algorithm="HS256",
        ),
        jwt.encode({"sub": str(user_id), "type": "access"}, settings.jwt_secret, algorithm="HS256"),
    ):
        try:
            decode_access_token(token, settings)
        except HTTPException as exc:
            assert exc.status_code == 401
        else:
            raise AssertionError("Invalid token accepted")


def test_private_routes_require_authentication() -> None:
    with TestClient(create_app()) as client:
        for path in ("/api/v1/users/me", "/api/v1/conversations", "/api/v1/tasks"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
