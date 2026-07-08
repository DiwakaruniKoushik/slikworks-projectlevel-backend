# tests/test_auth_verify_token.py

"""
Auth-tier unit tests for verify_supabase_token (security marker).

Covers the CORRECT, stable branches only:
    - missing / empty header        → 401
    - non-Bearer scheme             → 401
    - valid 200 + full payload      → SupabaseUser (token from header, id/email
                                       from response); outgoing request carries
                                       Bearer token + anon apikey
    - 200 with malformed payload    → KeyError → 401
    - Supabase unreachable          → httpx.RequestError → 503

DELIBERATELY NOT HERE — the non-200 rejection path. Today that path returns 500,
not 401, because the explicit `raise HTTPException(401)` sits inside the try and
is swallowed by the trailing `except Exception → 500` (HTTPException IS an
Exception, and there's no `except HTTPException: raise` guard). That's bug #1.
It is owned by test_auth_red_specs.py as an xfail(strict=True) acceptance spec —
NOT characterized here as a passing 500, so there's no double-bookkeeping when
the guard lands. That xfail test also runs, so it covers the non-200 branch and
the generic `except Exception` arm for coverage purposes.

Calling convention: verify_supabase_token is invoked DIRECTLY (not through the
app), so identity injection is irrelevant here — we exercise the real verifier.
`authorization` is always passed explicitly because its Header(None) default is
a truthy marker object when the function is called outside FastAPI.
"""

import httpx
import pytest
import respx
from httpx import Response
from fastapi import HTTPException

from app.config import settings
from app.middleware.auth import SupabaseUser, verify_supabase_token

pytestmark = pytest.mark.security

FAKE_SUPABASE_URL = "https://fake.supabase.test"
USER_ENDPOINT = f"{FAKE_SUPABASE_URL}/auth/v1/user"


@pytest.fixture
def supabase_env(monkeypatch):
    """Point the verifier at a respx-mockable host with a known anon key."""
    monkeypatch.setattr(settings, "SUPABASE_URL", FAKE_SUPABASE_URL)
    monkeypatch.setattr(settings, "SUPABASE_ANON_KEY", "anon-test")


# ── pre-request 401s (no httpx call, no respx) ─────────────────────────────────

async def test_missing_authorization_header_returns_401():
    with pytest.raises(HTTPException) as exc:
        await verify_supabase_token(authorization=None)
    assert exc.value.status_code == 401
    assert "required" in exc.value.detail.lower()


async def test_empty_authorization_header_treated_as_missing():
    # `not ""` is True → same guard as None → 401 "required".
    with pytest.raises(HTTPException) as exc:
        await verify_supabase_token(authorization="")
    assert exc.value.status_code == 401
    assert "required" in exc.value.detail.lower()


async def test_non_bearer_scheme_returns_401():
    with pytest.raises(HTTPException) as exc:
        await verify_supabase_token(authorization="Token abc123")
    assert exc.value.status_code == 401
    assert "format" in exc.value.detail.lower()


# ── success path ───────────────────────────────────────────────────────────────

async def test_valid_token_returns_user_and_sends_correct_headers(supabase_env):
    with respx.mock(assert_all_called=True) as respx_router:
        route = respx_router.get(USER_ENDPOINT).mock(
            return_value=Response(200, json={"id": "sb-123", "email": "u@slik.test"})
        )
        result = await verify_supabase_token(authorization="Bearer tok-abc")

    assert isinstance(result, SupabaseUser)
    # id/email come from the Supabase response body.
    assert result.id == "sb-123"
    assert result.email == "u@slik.test"
    # token is the raw bearer value from the header, NOT anything in the body.
    assert result.token == "tok-abc"

    # The outbound request to Supabase carried the bearer token and anon apikey.
    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer tok-abc"
    assert sent.headers["apikey"] == "anon-test"


async def test_token_extraction_strips_only_bearer_prefix(supabase_env):
    # token = authorization.replace("Bearer ", "") — the "Bearer " prefix is
    # dropped; the remaining opaque token is passed through verbatim.
    with respx.mock(assert_all_called=True) as respx_router:
        respx_router.get(USER_ENDPOINT).mock(
            return_value=Response(200, json={"id": "i", "email": "e@x.test"})
        )
        result = await verify_supabase_token(authorization="Bearer abc.def.ghi")
    assert result.token == "abc.def.ghi"


# ── malformed 200 payloads → KeyError → 401 ────────────────────────────────────

async def test_ok_response_missing_id_returns_401(supabase_env):
    with respx.mock(assert_all_called=True) as respx_router:
        respx_router.get(USER_ENDPOINT).mock(
            return_value=Response(200, json={"email": "e@x.test"})  # no "id"
        )
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer tok")
    assert exc.value.status_code == 401
    assert "payload" in exc.value.detail.lower()


async def test_ok_response_missing_email_returns_401(supabase_env):
    with respx.mock(assert_all_called=True) as respx_router:
        respx_router.get(USER_ENDPOINT).mock(
            return_value=Response(200, json={"id": "sb-1"})  # no "email"
        )
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer tok")
    assert exc.value.status_code == 401
    assert "payload" in exc.value.detail.lower()


# ── transport failure → RequestError → 503 ─────────────────────────────────────

async def test_supabase_connection_error_returns_503(supabase_env):
    # httpx.ConnectError is an httpx.RequestError subclass → caught by the
    # `except httpx.RequestError` arm BEFORE the generic catch-all → 503.
    with respx.mock(assert_all_called=True) as respx_router:
        respx_router.get(USER_ENDPOINT).mock(
            side_effect=httpx.ConnectError("connection refused")
        )
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer tok")
    assert exc.value.status_code == 503
    assert "unavailable" in exc.value.detail.lower()


async def test_supabase_timeout_returns_503(supabase_env):
    # TimeoutException is also a RequestError subclass — same 503 arm.
    with respx.mock(assert_all_called=True) as respx_router:
        respx_router.get(USER_ENDPOINT).mock(
            side_effect=httpx.ConnectTimeout("timed out")
        )
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer tok")
    assert exc.value.status_code == 503