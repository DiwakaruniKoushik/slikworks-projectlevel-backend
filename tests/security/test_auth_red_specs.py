# tests/security/test_auth_red_specs.py

"""
Security-tier RED SPECS — executable acceptance criteria for the live auth bug.

Each test asserts the CORRECT (post-fix) behavior and is marked
xfail(strict=True). Today each FAILS (bug present) → xfail → suite stays green.
When the bug is fixed the test PASSES → XPASS → strict=True turns XPASS into a
FAILURE → forces removal of the xfail marker. The assertion is the spec, the
marker is "known broken", and green is only achievable by fixing the code and
deleting the marker.

  BUG #1  app/middleware/auth.py :: verify_supabase_token
    On a non-200 Supabase response the code does `raise HTTPException(401)`,
    but that raise sits INSIDE the try, and the trailing
    `except Exception → HTTPException(500)` swallows it (HTTPException IS an
    Exception; there is no `except HTTPException: raise` guard before the
    catch-all — unlike users.py which HAS that guard). Result: invalid/expired
    token → 500 instead of 401.
    FIX: add `except HTTPException: raise` before `except Exception`, OR move the
    non-200 raise outside the try. Then a bad token → 401. Both specs below hit
    the SAME line, so the fix flips BOTH to XPASS at once — remove both markers
    together.

FORMER BUG #2 (accept-privacy already-accepted string-date crash): DROPPED. The
accept_privacy_policy update always sets updatedAt=now, so a matched user always
has modified_count >= 1 → the `modified_count == 0` "already accepted" branch is
UNREACHABLE in normal operation (confirmed by the integration run — a
pre-accepted user still took the success path). A strict xfail on an unreachable
branch can never XPASS, so it would sit as a permanent no-op. The branch's
unguarded .isoformat() is latent defensive-code risk only, tracked in comments
in test_users_routes.py, not as a spec here.
"""

import httpx
import pytest
import respx
from httpx import Response
from fastapi import HTTPException

from app.config import settings
from app.middleware.auth import verify_supabase_token

pytestmark = pytest.mark.security

FAKE_SUPABASE_URL = "https://fake.supabase.test"
USER_ENDPOINT = f"{FAKE_SUPABASE_URL}/auth/v1/user"


@pytest.fixture
def supabase_env(monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", FAKE_SUPABASE_URL)
    monkeypatch.setattr(settings, "SUPABASE_ANON_KEY", "anon-test")


# ── BUG #1 : non-200 Supabase response must yield 401, not 500 ─────────────────

@pytest.mark.xfail(
    strict=True,
    reason="BUG #1: non-200 Supabase → the 401 raise is swallowed by the generic "
           "except → 500. Fix: add `except HTTPException: raise` before the "
           "catch-all (or hoist the raise out of the try). Then delete this "
           "marker (and its sibling below — same fix flips both).",
)
async def test_invalid_token_returns_401_not_500(supabase_env):
    # Supabase rejects the token (401). The verifier SHOULD surface 401.
    # Today it surfaces 500 (the raise is eaten by `except Exception`).
    with respx.mock:
        respx.get(USER_ENDPOINT).mock(return_value=Response(401, json={}))
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer expired-token")
    assert exc.value.status_code == 401


@pytest.mark.xfail(
    strict=True,
    reason="BUG #1 (403 variant, SAME line): a non-200/non-401 Supabase status "
           "must still map to 401 'invalid or expired', not 500. Fixed by the "
           "same change as the 401 spec above — remove both markers together.",
)
async def test_forbidden_upstream_status_returns_401_not_500(supabase_env):
    # Any non-200 hits the same `raise HTTPException(401)` line → same 500 swallow.
    with respx.mock:
        respx.get(USER_ENDPOINT).mock(return_value=Response(403, json={}))
        with pytest.raises(HTTPException) as exc:
            await verify_supabase_token(authorization="Bearer forbidden-token")
    assert exc.value.status_code == 401