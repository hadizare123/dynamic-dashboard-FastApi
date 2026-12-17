import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from main import app
from app.Directory.database import engine, get_db
from app.models.auth import User, LoginSession, LoginLimit
from app.services.passwords import hash_password, verify_password
from app.api.v1.auth import COOKIE, token_digest


@pytest.fixture
def auth_client():
    # Outer transaction keeps all test accounts, sessions and counters temporary.
    with engine.connect() as connection:
        transaction = connection.begin()
        db = Session(bind=connection, join_transaction_mode="create_savepoint")
        username = "test-" + secrets.token_hex(8)
        password = secrets.token_urlsafe(18)
        user = User(username=username, password_hash=hash_password(password))
        db.add(user)
        db.query(LoginLimit).filter_by(bucket=token_digest("ip:testclient")).delete()
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        try:
            with TestClient(app) as client:
                yield client, db, user, password
        finally:
            app.dependency_overrides.clear()
            db.close()
            transaction.rollback()


def sign_in(client, user, password):
    return client.post("/api/auth/login", json={"username": user.username, "password": password},
                       headers={"X-Dashboard-CSRF": "1", "Origin": "http://localhost:5173"})

def test_search_users_requires_admin_and_filters_results(auth_client):
    client, db, user, password = auth_client
    assert client.get("/api/admin/users/search", params={"q": user.username}).status_code == 401
    assert sign_in(client, user, password).status_code == 200
    assert client.get("/api/admin/users/search", params={"q": user.username}).status_code == 403
    user.is_admin = True
    db.commit()
    by_name = client.get("/api/admin/users/search", params={"q": user.username.upper()})
    assert by_name.status_code == 200
    assert [item["userId"] for item in by_name.json()] == [user.user_id]
    by_id = client.get("/api/admin/users/search", params={"q": str(user.user_id)})
    assert any(item["userId"] == user.user_id for item in by_id.json())
    assert client.get("/api/admin/users/search", params={"q": "   "}).json() == []
    assert client.get("/api/admin/users/search", params={"q": user.username + "%"}).json() == []


def test_password_storage():
    password = "a sufficiently long password"
    first, second = hash_password(password), hash_password(password)
    assert first != second and password not in first
    assert verify_password(password, first)
    assert not verify_password("wrong password", first)


def test_login_logout_and_protected_routes(auth_client):
    client, db, user, password = auth_client
    assert client.get("/dashboards/list").status_code == 401
    assert sign_in(client, user, "wrong password").status_code == 401
    result = sign_in(client, user, password)
    assert result.status_code == 200
    assert "password" not in result.text
    assert "HttpOnly" in result.headers["set-cookie"]
    assert "SameSite=lax" in result.headers["set-cookie"]
    assert client.get("/api/auth/me").json()["username"] == user.username
    assert client.get("/dashboards/list").status_code == 200
    token = client.cookies[COOKIE]
    assert db.get(LoginSession, token) is None
    assert db.get(LoginSession, token_digest(token))
    assert client.post("/api/auth/logout").status_code == 403
    assert client.post("/api/auth/logout", headers={"X-Dashboard-CSRF": "1"}).status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.set(COOKIE, token)
    assert client.get("/dashboards/list").status_code == 401


def test_expired_and_disabled_session(auth_client):
    client, db, user, password = auth_client
    assert sign_in(client, user, password).status_code == 200
    session = db.get(LoginSession, token_digest(client.cookies[COOKIE]))
    session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert sign_in(client, user, password).status_code == 200
    user.is_active = False
    db.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert sign_in(client, user, password).status_code == 401


def test_csrf_and_attempt_limit(auth_client):
    client, db, user, password = auth_client
    assert client.post("/api/auth/login", json={"username": user.username, "password": password},
                       headers={"X-Dashboard-CSRF": "1", "Origin": "https://invalid.example"}).status_code == 403
    for _ in range(10):
        assert sign_in(client, user, "incorrect").status_code == 401
    assert sign_in(client, user, password).status_code == 429


def test_user_management_requires_admin_and_revokes_sessions(auth_client):
    client, db, user, password = auth_client
    assert client.get("/api/admin/users").status_code == 401
    assert sign_in(client, user, password).status_code == 200
    assert client.get("/api/admin/users").status_code == 403
    user.is_admin = True
    db.commit()
    headers = {"X-Dashboard-CSRF": "1"}
    name = "created-" + secrets.token_hex(8)
    secret = secrets.token_urlsafe(18)
    response = client.post("/api/admin/users", headers=headers, json={"username": name, "password": secret})
    assert response.status_code == 201
    account = response.json()
    assert not account["isAdmin"] and "password" not in response.text
    assert client.post("/api/admin/users", headers=headers, json={"username": name, "password": secret}).status_code == 409
    assert client.put("/api/admin/users/" + str(user.user_id), headers=headers,
                      json={"username": user.username, "isActive": False}).status_code == 422
    with TestClient(app) as other:
        assert sign_in(other, type("Account", (), {"username": name})(), secret).status_code == 200
        updated = client.put("/api/admin/users/" + str(account["userId"]), headers=headers,
                             json={"username": name, "password": secrets.token_urlsafe(18)})
        assert updated.status_code == 200
        assert other.get("/api/auth/me").status_code == 401
