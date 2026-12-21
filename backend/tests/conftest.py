from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from rackalert import clock
from rackalert.app import create_app
from rackalert.config import Settings
from rackalert.security import totp
from rackalert.security.crypto import SecretBox

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def _reset_clock():
    clock.reset()
    yield
    clock.reset()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        env="test",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        data_key=SecretBox.generate_key(),
        argon2_time_cost=1,
        argon2_memory_kib=1024,
        argon2_parallelism=1,
        login_max_per_minute=5,
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app) -> TestClient:
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def csrf(c: TestClient) -> None:
    token = c.cookies.get("ra_csrf")
    if token:
        c.headers["X-CSRF-Token"] = token


def signup(c: TestClient, email="alice@example.com", password=PASSWORD, name="Alice"):
    r = c.post(
        "/api/auth/signup", json={"email": email, "password": password, "display_name": name}
    )
    assert r.status_code == 201, r.text
    return r.json()


def login(c: TestClient, email="alice@example.com", password=PASSWORD, code=None):
    body = {"email": email, "password": password}
    if code:
        body["code"] = code
    r = c.post("/api/auth/login", json=body)
    csrf(c)
    return r


def freeze_at(seconds_since_epoch: float) -> datetime:
    dt = datetime.fromtimestamp(seconds_since_epoch, UTC)
    clock.freeze(dt)
    return dt


def enroll_2fa(c: TestClient) -> tuple[str, list[str]]:
    """Enable 2FA for the logged-in user. Returns (secret, recovery_codes)."""
    r = c.post("/api/auth/2fa/setup")
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    code = totp.code_at(secret, clock.utcnow())
    r = c.post("/api/auth/2fa/enable", json={"code": code})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def next_code(secret: str, steps_ahead: int = 1) -> str:
    """Code for a future step (allowed by the ±1 drift window) – avoids sleeping."""
    clock.advance(30 * steps_ahead)
    return totp.code_at(secret, clock.utcnow())
