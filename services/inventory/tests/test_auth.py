"""Which tokens the inventory service accepts. The users service issues them; this one only checks them.

These call the auth functions directly, so they need no database.
"""

import time
import uuid
import warnings

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jwt.warnings import InsecureKeyLengthWarning

from app.auth import current_user, decode_access_token, seller_or_admin
from app.config import get_settings


def token(key=None, algorithm="HS256", drop=(), **changes) -> str:
    now = int(time.time())
    claims = {"token_type": "access", "user_id": str(uuid.uuid4()), "role": "seller", "iat": now, "exp": now + 300}
    claims |= changes
    for name in drop:
        claims.pop(name)
    return jwt.encode(claims, key or get_settings().jwt_signing_key, algorithm=algorithm)


def other_algorithm_token() -> str:
    """Signed with the right key but HS512, which this service doesn't accept."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", InsecureKeyLengthWarning)  # the test key is short for HS512
        return token(algorithm="HS512")


def bearer(value: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=value)


def refused(credentials) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        current_user(credentials)
    return error.value


def test_a_valid_access_token_gives_the_user_and_role():
    user_id = uuid.uuid4()
    raw = token(user_id=str(user_id), role="admin")

    user = current_user(bearer(raw))

    assert (user.id, user.role, user.token) == (user_id, "admin", raw)


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(token(exp=int(time.time()) - 1), id="expired"),
        pytest.param(token(key="someone-elses-key-that-is-also-long-enough"), id="wrong key"),
        pytest.param(token(token_type="refresh"), id="refresh token"),
        pytest.param(token(drop=["exp"]), id="no expiry"),
        pytest.param(token(drop=["user_id"]), id="no user"),
        pytest.param(token(drop=["token_type"]), id="no token type"),
        pytest.param(token(user_id="not-a-uuid"), id="user id not a uuid"),
        pytest.param(other_algorithm_token(), id="other algorithm"),
        pytest.param(jwt.encode({"token_type": "access", "user_id": str(uuid.uuid4()), "exp": 9999999999},
                                None, algorithm="none"), id="unsigned"),
        pytest.param("not.a.jwt", id="garbage"),
    ],
)
def test_bad_tokens_get_a_401_that_asks_for_a_bearer_token(raw):
    error = refused(bearer(raw))
    assert error.status_code == 401
    assert error.headers == {"WWW-Authenticate": "Bearer"}
    assert error.detail == "A valid access token is required."


def test_no_token_at_all_gets_the_same_401():
    assert refused(None).status_code == 401


def test_a_token_without_a_role_is_treated_as_no_role():
    user = current_user(bearer(token(drop=["role"])))
    assert user.role == ""
    with pytest.raises(HTTPException) as error:
        seller_or_admin(user)
    assert error.value.status_code == 403


@pytest.mark.parametrize(("role", "allowed"), [("seller", True), ("admin", True), ("customer", False), ("", False)])
def test_only_sellers_and_admins_can_manage_stock(role, allowed):
    user = current_user(bearer(token(role=role)))
    if allowed:
        assert seller_or_admin(user) is user
    else:
        with pytest.raises(HTTPException) as error:
            seller_or_admin(user)
        assert (error.value.status_code, error.value.detail) == (403, "Only sellers and admins can manage stock.")


def test_decoding_returns_the_claims_of_an_access_token():
    claims = decode_access_token(token(role="seller", jti="abc"))
    assert (claims["token_type"], claims["role"], claims["jti"]) == ("access", "seller", "abc")
