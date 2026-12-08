from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import app.api.routes.health as health_routes
from app.main import app


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "health-test-123"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "health-test-123"
    body = response.json()
    assert body["status"] == "healthy"
    assert body["service"]
    assert body["timestamp"]


def test_health_does_not_depend_on_database(monkeypatch) -> None:
    def fail_if_database_is_checked():
        raise AssertionError("liveness endpoint must not check database")

    monkeypatch.setattr(
        health_routes,
        "_database_available",
        fail_if_database_is_checked,
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["database"] == "unknown"


def test_readiness_reports_database_availability(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    monkeypatch.setattr(
        health_routes,
        "get_session_factory",
        lambda: sessionmaker(bind=engine),
    )
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/ready")
    finally:
        engine.dispose()

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["database"] == "healthy"


def test_readiness_fails_when_database_is_unavailable(monkeypatch) -> None:
    class FailedSession:
        def __enter__(self):
            raise SQLAlchemyError("private database details")

        def __exit__(self, *args) -> None:
            return None

    monkeypatch.setattr(
        health_routes,
        "get_session_factory",
        lambda: lambda: FailedSession(),
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json()["detail"]["database"] == "unavailable"
    assert "private database details" not in response.text
