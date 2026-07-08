# tests/integration/test_users_routes.py

"""
Integration tests for app.api.v1.users (Docker: MongoDB testcontainer).

Routes:
  GET  /users/me              three-way resolution:
                                (a) found by supabaseId → return
                                (b) legacy googleSub doc (email match, no
                                    supabaseId) → stamp supabaseId, preserve data
                                (c) truly new → insert
                              plus to_iso() surviving str OR datetime timestamps
  POST /users/accept-privacy  404 (no user) and success (modified) paths.

EMAIL DOMAIN: `.dev`, not `.test`. /me returns a UserResponse with an `email`
field that is a plain str (UserResponse.email is str, not EmailStr) — so /me
itself tolerates `.test`. BUT accept-privacy and the users collection are shared
with the members flow where EmailStr applies, so we keep `.dev` everywhere for
consistency and to avoid a mixed-domain fixture.

ALREADY-ACCEPTED BRANCH IS UNREACHABLE (correction from first run):
accept_privacy_policy's update ALWAYS sets updatedAt=now (and
privacyPolicyAcceptedAt=now), so for a matched user modified_count is ALWAYS
>= 1 — the `modified_count == 0` "already accepted" branch never executes in
normal operation. (Confirmed by the first run: a pre-accepted user still took
the success path.) That branch is dead defensive code, same category as
change_role's modified_count==0 → 500. It is therefore NOT tested here, and the
former "bug #2" (its unguarded .isoformat() on a string date) is dropped — a
strict xfail on an unreachable branch can never XPASS, so it would prove nothing.
"""

from datetime import datetime

import pytest

pytestmark = pytest.mark.integration

ME = "/api/v1/users/me"
ACCEPT = "/api/v1/users/accept-privacy"


# ── GET /me: path (a) found by supabaseId ────────────────────────────────────

async def test_me_returns_existing_user_by_supabase_id(client):
    # The client fixture seeded the owner WITH supabaseId → path (a).
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == client.owner_email
    assert body["supabaseId"] == client.owner_supabase_id
    assert body["id"] == client.owner_id
    assert body["privacyPolicyAccepted"] is False


# ── GET /me: path (c) truly new user ─────────────────────────────────────────

async def test_me_creates_new_user_when_none_exists(client, test_db):
    # An identity with no users doc and no legacy match → insert.
    client.as_user("brand-new@x.dev", "sb-brand-new")
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "brand-new@x.dev"
    assert body["supabaseId"] == "sb-brand-new"
    assert body["privacyPolicyAccepted"] is False

    # Persisted.
    doc = await test_db.users.find_one({"supabaseId": "sb-brand-new"})
    assert doc is not None
    assert doc["email"] == "brand-new@x.dev"


# ── GET /me: path (b) legacy googleSub link ──────────────────────────────────

async def test_me_links_legacy_googlesub_user_preserving_data(client, test_db):
    # Legacy doc: matching email, NO supabaseId, carries pre-existing data.
    legacy = await test_db.users.insert_one({
        "email": "legacy@x.dev",
        # no supabaseId
        "googleSub": "old-google-123",
        "someLegacyField": "keep-me",
        "createdAt": datetime(2023, 5, 1),
        "updatedAt": datetime(2023, 5, 1),
        "privacyPolicyAccepted": True,
        "privacyPolicyAcceptedAt": datetime(2023, 5, 2),
    })

    client.as_user("legacy@x.dev", "sb-legacy-new")
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    # Returned as the SAME doc (same _id), now stamped with supabaseId.
    assert body["id"] == str(legacy.inserted_id)
    assert body["supabaseId"] == "sb-legacy-new"
    # Preserved legacy state (privacy acceptance survived the link).
    assert body["privacyPolicyAccepted"] is True

    doc = await test_db.users.find_one({"_id": legacy.inserted_id})
    assert doc["supabaseId"] == "sb-legacy-new"
    assert doc["someLegacyField"] == "keep-me"      # data preserved
    assert "migratedAt" in doc                       # link stamped


async def test_me_to_iso_survives_string_timestamps_on_legacy_doc(client, test_db):
    # A legacy doc whose timestamps are STRINGS (not datetimes). /me's to_iso()
    # passes strings through unchanged → no crash. This is the guarded read that
    # contrasts with accept-privacy's UNGUARDED .isoformat() — the difference
    # being that accept-privacy's unguarded branch is unreachable anyway (see
    # module docstring).
    legacy = await test_db.users.insert_one({
        "email": "strings@x.dev",
        "createdAt": "2023-01-01T00:00:00",         # STRING
        "updatedAt": "2023-01-02T00:00:00",         # STRING
        "privacyPolicyAccepted": True,
        "privacyPolicyAcceptedAt": "2023-01-03T00:00:00",  # STRING
    })
    client.as_user("strings@x.dev", "sb-strings")
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    # Strings passed through verbatim.
    assert body["createdAt"] == "2023-01-01T00:00:00"
    assert body["privacyPolicyAcceptedAt"] == "2023-01-03T00:00:00"


async def test_me_to_iso_handles_missing_timestamps(client, test_db):
    # A doc missing createdAt/updatedAt entirely → to_iso(None-ish) supplies a
    # fresh ISO string rather than crashing. (updatedAt is required by
    # UserResponse; to_iso fills it.)
    legacy = await test_db.users.insert_one({
        "email": "notime@x.dev",
        # no createdAt / updatedAt
    })
    client.as_user("notime@x.dev", "sb-notime")
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    # Parseable ISO strings, not null.
    datetime.fromisoformat(body["createdAt"])
    datetime.fromisoformat(body["updatedAt"])


# ── POST /accept-privacy ─────────────────────────────────────────────────────

async def test_accept_privacy_success(client, test_db):
    # Owner starts with privacyPolicyAccepted False (fixture default) →
    # modified_count >= 1 → success path.
    r = await client.post(ACCEPT)
    assert r.status_code == 200
    body = r.json()
    assert "accepted successfully" in body["message"].lower()
    # Parseable timestamp.
    datetime.fromisoformat(body["acceptedAt"])

    doc = await test_db.users.find_one({"supabaseId": client.owner_supabase_id})
    assert doc["privacyPolicyAccepted"] is True
    assert doc["privacyPolicyAcceptedAt"] is not None


async def test_accept_privacy_user_not_found_404(client):
    # An identity with NO users doc → matched_count 0 → 404. Use an identity the
    # fixture didn't seed AND that won't be created (accept-privacy does not
    # create users, unlike /me).
    client.as_user("nouser@x.dev", "sb-nouser")
    r = await client.post(ACCEPT)
    assert r.status_code == 404
    assert "user not found" in r.json()["detail"].lower()


async def test_accept_privacy_second_call_still_succeeds(client, test_db):
    # CORRECTION of the prior "already accepted" test: because the update always
    # sets updatedAt=now, a SECOND accept on an already-accepted user STILL has
    # modified_count >= 1 (updatedAt changed) → the success path runs again, NOT
    # the modified_count==0 branch. So the endpoint returns the success message,
    # not "already accepted". This test pins that real behavior.
    #
    # Pre-accept the owner with a DATETIME value first.
    await test_db.users.update_one(
        {"supabaseId": client.owner_supabase_id},
        {"$set": {
            "privacyPolicyAccepted": True,
            "privacyPolicyAcceptedAt": datetime(2024, 1, 1, 0, 0, 0),
        }},
    )
    r = await client.post(ACCEPT)
    assert r.status_code == 200
    body = r.json()
    # updatedAt always changes → modified_count >= 1 → success path.
    assert "accepted successfully" in body["message"].lower()
    # The stored acceptedAt was overwritten with a fresh "now" timestamp.
    datetime.fromisoformat(body["acceptedAt"])
    assert body["acceptedAt"] != datetime(2024, 1, 1, 0, 0, 0).isoformat()