from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from moveme.config import Settings
from moveme.database import Base
from moveme.main import create_app
from moveme.models import User
from moveme.security import hash_password


PASSWORD = "MoveMe-testing-password-2026!"


@pytest.fixture
def app(tmp_path):
    database_path = (tmp_path / "test.db").as_posix()
    app = create_app(
        database_url=f"sqlite:///{database_path}",
        settings=Settings(
            database_url=f"sqlite:///{database_path}",
            secret_key="test-signing-key-with-at-least-32-bytes",
            token_expiry_minutes=60,
            payment_hold_minutes=5,
            cors_origins=(),
            environment="test",
        ),
        initialize_schema=True,
    )
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def accounts(app, client):
    session = app.state.session_factory()
    session.add(
        User(
            full_name="Test Administrator",
            email="admin@moveme.test",
            phone="+2348000000010",
            password_hash=hash_password(PASSWORD),
            role="admin",
            enabled=True,
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    session.commit()
    session.close()

    users = {}
    for role, name, email, phone in [
        ("driver", "Test Driver", "driver@moveme.test", "+2348000000011"),
        ("passenger", "Passenger One", "one@moveme.test", "+2348000000012"),
        ("passenger", "Passenger Two", "two@moveme.test", "+2348000000013"),
    ]:
        response = client.post(
            "/auth/register",
            json={
                "full_name": name,
                "email": email,
                "phone": phone,
                "password": PASSWORD,
                "role": role,
            },
        )
        assert response.status_code == 201
        token = client.post(
            "/auth/login", json={"email": email, "password": PASSWORD}
        ).json()["access_token"]
        users[email] = {
            "id": response.json()["user"]["id"],
            "token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }
    token = client.post(
        "/auth/login",
        json={"email": "admin@moveme.test", "password": PASSWORD},
    ).json()["access_token"]
    users["admin@moveme.test"] = {
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"},
    }
    return users


@pytest.fixture
def route_id(client, accounts):
    response = client.post(
        "/admin/routes",
        headers=accounts["admin@moveme.test"]["headers"],
        json={
            "origin": "Central Station",
            "destination": "Airport",
            "duration_minutes": 60,
            "solo_fare_cents": 1200000,
            "pooled_fare_cents": 350000,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["route"]["id"]


def publish_departure(client, accounts, route_id, starts_at=None, mode="pooled"):
    headers = accounts["driver@moveme.test"]["headers"]
    vehicle_response = client.put(
        "/vehicles/me",
        headers=headers,
        json={
            "description": "Blue sedan",
            "registration_identifier": "TEST-001",
            "capacity": 3,
        },
    )
    assert vehicle_response.status_code == 200, vehicle_response.text
    start = starts_at or datetime.now(UTC) + timedelta(hours=2)
    response = client.post(
        "/departures",
        headers=headers,
        json={
            "route_id": route_id,
            "starts_at": start.isoformat(),
            "mode": mode,
        },
    )
    return response


@pytest.fixture
def departure_factory(client, accounts, route_id):
    return lambda starts_at=None, mode="pooled": publish_departure(
        client, accounts, route_id, starts_at, mode
    )
