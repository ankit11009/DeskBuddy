from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import create_app


def test_liveness_and_request_id() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


def test_readiness_unavailable_on_database_failure() -> None:
    with patch("app.api.v1.check_database", new_callable=AsyncMock) as check:
        check.side_effect = OSError("database unavailable")
        with TestClient(create_app()) as client:
            response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


def test_readiness_ok() -> None:
    with patch("app.api.v1.check_database", new_callable=AsyncMock):
        with TestClient(create_app()) as client:
            response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_not_found_uses_error_envelope() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/missing")
    assert response.status_code == 404
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
