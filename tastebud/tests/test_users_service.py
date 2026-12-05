from __future__ import annotations

import pytest

from app.config import Settings
from app.services import users


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("  Joe ", "joe"), ("andy_cooks", "andy_cooks"), ("a.b-c", "a.b-c"), ("J2", "j2")],
)
def test_valid_usernames(raw: str, expected: str) -> None:
    assert users.validate_username(raw) == expected


@pytest.mark.parametrize("raw", ["", "a", "-joe", "joe smith", "joe#1", "x" * 33, "joe!"])
def test_invalid_usernames(raw: str) -> None:
    with pytest.raises(users.UserError):
        users.validate_username(raw)


def test_password_length(settings: Settings) -> None:
    users.validate_password("x" * 12, settings)
    with pytest.raises(users.UserError):
        users.validate_password("x" * 11, settings)
    with pytest.raises(users.UserError):
        users.validate_password("x" * 1025, settings)


def test_hash_and_verify() -> None:
    hashed = users.hash_password("a-long-password")
    assert hashed.startswith("$argon2id$")
    assert users.verify_password(hashed, "a-long-password")
    assert not users.verify_password(hashed, "wrong")
    assert not users.verify_password("not-a-hash", "a-long-password")
