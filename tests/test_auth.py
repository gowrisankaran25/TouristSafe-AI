"""Authentication and role-based access tests."""
from __future__ import annotations

from app.models import User


def test_landing_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"TouristSafe AI" in response.data


def test_registration_creates_tourist(client, app):
    response = client.post("/register", data={
        "username": "newuser", "email": "newuser@example.com", "full_name": "New User",
        "phone": "+919876543210", "password": "Strong@123", "confirm_password": "Strong@123",
        "blood_group": "O+", "preferred_language": "en", "accept_privacy": "y",
    }, follow_redirects=True)
    assert response.status_code == 200
    with app.app_context():
        user = User.query.filter_by(username="newuser").first()
        assert user is not None and user.role == "tourist"
        assert user.password_hash != "Strong@123"
        assert user.check_password("Strong@123")


def test_registration_rejects_short_password(client):
    response = client.post("/register", data={
        "username": "weak", "email": "weak@example.com", "full_name": "Weak User",
        "phone": "+919876543210", "password": "short", "confirm_password": "short",
        "accept_privacy": "y",
    })
    assert response.status_code == 200
    assert b"Password" in response.data


def test_login_logout_flow(client, tourist):
    with client.session_transaction() as session:
        assert "user_id" not in session
    response = client.post("/login", data={"identity": "testtourist", "password": "Test@12345"}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Welcome back" in response.data
    with client.session_transaction() as session:
        assert session["_user_id"] == str(tourist.id)
    client.get("/logout")
    with client.session_transaction() as session:
        assert "_user_id" not in session


def test_role_protection(client, tourist, admin):
    client.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
    assert client.get("/admin/dashboard").status_code == 403
    client.get("/logout")
    client.post("/login", data={"identity": "testadmin", "password": "Test@12345"})
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/tourist/dashboard").status_code == 302
