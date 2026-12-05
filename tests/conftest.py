"""Pytest fixtures for TouristSafe AI."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db as database  # noqa: E402
from app.models import User  # noqa: E402


@pytest.fixture()
def app():
    app = create_app("testing")
    with app.app_context():
        database.create_all()
        yield app
        database.session.remove()
        database.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def make_user(username, role="tourist", password="Test@12345", **extra):
    user = User(
        username=username, email=f"{username}@example.com", full_name=username.title(),
        phone=f"+9198765{len(username):06d}", role=role, **extra,
    )
    user.set_password(password)
    db = database
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture()
def tourist(app):
    return make_user("testtourist")


@pytest.fixture()
def admin(app):
    return make_user("testadmin", role="admin")


@pytest.fixture()
def rescue(app):
    return make_user("testrescue", role="rescue")
