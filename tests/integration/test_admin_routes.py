# tests/integration/test_admin_routes.py

"""
Integration tests for app.api.v1.admin (Docker: MongoDB testcontainer).

Routes:
  GET   /feature-access/me              NO admin needed; admin→all True + isAdmin;
                                        non-admin→per-feature email membership;
                                        snake→camel remap
  GET   /admin/feature-access           require_admin; lists all FEATURES w/ labels
  PATCH /admin/feature-access/{feature} require_admin; allowlist update, unknown
                                        feature 400, symmetric-difference notify
  POST  /admin/feature-access/seed-from-env  skip-if-populated, env read,
                                        fta/verification_review NOT in env_map

require_admin runs FOR REAL: admin tests pair client.as_admin() with admin_env.
The CLOSED gate is also tested (admin identity, no admin_env → real 403), which
proves the gate isn't a no-op.

Subtle branch pinned: PATCH notifies only the symmetric_difference of old vs new
emails. Patching with an unchanged set → empty diff → ZERO send_to_user calls.
"""

import os

import pytest

pytestmark = pytest.mark.integration

ME = "/api/v1/feature-access/me"
LIST = "/api/v1/admin/feature-access"
PATCH_BASE = "/api/v1/admin/feature-access"
SEED = "/api/v1/admin/feature-access/seed-from-env"

ALL_FEATURES = [
    "hara", "fmea", "fmeda", "hazop", "scenario_generation",
    "stpa", "fta", "requirements", "verification_review",
]


# ── GET /feature-access/me ───────────────────────────────────────────────────

async def test_me_admin_sees_all_features_true(client, admin_env):
    # Admin identity + admin_env → is_admin True → every feature True, isAdmin True.
    client.as_admin()
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    assert body["isAdmin"] is True
    for key in ["hara", "fmea", "fmeda", "stpa", "fta", "hazop",
                "scenarioGeneration", "requirements", "verificationReview"]:
        assert body[key] is True, f"{key} should be True for admin"


async def test_me_non_admin_reflects_db_membership(client, test_db):
    # Default owner (not in ADMIN_EMAILS, no admin_env). Grant hazop + verification.
    await test_db.feature_access.insert_many([
        {"feature": "hazop", "emails": [client.owner_email]},
        {"feature": "verification_review", "emails": [client.owner_email]},
    ])
    r = await client.get(ME)
    assert r.status_code == 200
    body = r.json()
    assert body["isAdmin"] is False
    assert body["hazop"] is True
    assert body["verificationReview"] is True     # snake→camel remap
    # Ungranted features stay False.
    assert body["fmea"] is False
    assert body["scenarioGeneration"] is False


async def test_me_email_match_is_case_and_space_insensitive(client, test_db):
    # Stored allowlist has different case; membership check lowercases/strips both.
    await test_db.feature_access.insert_one({
        "feature": "fmea",
        "emails": [f"  {client.owner_email.upper()}  "],
    })
    r = await client.get(ME)
    assert r.json()["fmea"] is True


async def test_me_no_docs_all_false_for_non_admin(client):
    r = await client.get(ME)
    body = r.json()
    assert body["isAdmin"] is False
    assert all(
        body[k] is False
        for k in ["hara", "fmea", "fmeda", "stpa", "fta", "hazop",
                  "scenarioGeneration", "requirements", "verificationReview"]
    )


# ── GET /admin/feature-access (list) ─────────────────────────────────────────

async def test_list_requires_admin_closed_gate(client):
    # Admin IDENTITY but NO admin_env → email not in ADMIN_EMAILS → real 403.
    # This proves require_admin actually gates.
    client.as_admin()
    r = await client.get(LIST)
    assert r.status_code == 403
    assert "admin access required" in r.json()["detail"].lower()


async def test_list_returns_all_features_with_labels(client, admin_env, test_db):
    client.as_admin()
    await test_db.feature_access.insert_one({
        "feature": "hazop", "emails": ["a@x.test", "b@x.test"],
        "updated_at": "2025-01-01T00:00:00", "updated_by": "prev@x.test",
    })
    r = await client.get(LIST)
    assert r.status_code == 200
    items = r.json()
    # One item per FEATURE, in FEATURES order, with a human label.
    features_returned = [it["feature"] for it in items]
    assert set(features_returned) == set(ALL_FEATURES)
    hazop = next(it for it in items if it["feature"] == "hazop")
    assert hazop["label"] == "HAZOP"
    assert set(hazop["emails"]) == {"a@x.test", "b@x.test"}
    assert hazop["updatedBy"] == "prev@x.test"
    # A feature with no DB doc still appears, with empty emails.
    fmea = next(it for it in items if it["feature"] == "fmea")
    assert fmea["emails"] == []


async def test_list_non_admin_identity_forbidden(client, admin_env):
    # admin_env is active, but the DEFAULT OWNER identity (not ADMIN_EMAIL) →
    # not admin → 403. (admin_env only whitelists ADMIN_EMAIL.)
    r = await client.get(LIST)  # still the seeded owner, not as_admin()
    assert r.status_code == 403


# ── PATCH /admin/feature-access/{feature} ────────────────────────────────────

async def test_patch_sets_allowlist_and_normalizes(client, admin_env, test_db):
    client.as_admin()
    r = await client.patch(
        f"{PATCH_BASE}/hazop",
        json={"emails": ["  A@X.test  ", "b@x.test", "A@x.TEST", ""]},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["feature"] == "hazop"
    # Normalized: lowercased, stripped, deduped (A@X.test == A@x.TEST), blank
    # dropped → 2 distinct emails.
    assert body["emailCount"] == 2

    doc = await test_db.feature_access.find_one({"feature": "hazop"})
    assert sorted(doc["emails"]) == ["a@x.test", "b@x.test"]
    assert doc["updated_by"] == admin_env


async def test_patch_notifies_only_affected_users(client, admin_env, test_db, broadcasts):
    # Start with {a, b}. Patch to {b, c}. Symmetric difference = {a (removed),
    # c (added)} → exactly two send_to_user calls; b (unchanged) NOT notified.
    client.as_admin()
    await test_db.feature_access.insert_one({
        "feature": "fmea", "emails": ["a@x.test", "b@x.test"],
    })
    r = await client.patch(
        f"{PATCH_BASE}/fmea",
        json={"emails": ["b@x.test", "c@x.test"]},
    )
    assert r.status_code == 200

    notified = {c["email"] for c in broadcasts.calls if c["method"] == "send_to_user"}
    assert notified == {"a@x.test", "c@x.test"}
    assert "b@x.test" not in notified
    # Each notification is a feature_access:updated event.
    for c in broadcasts.calls:
        if c["method"] == "send_to_user":
            assert c["message"]["type"] == "feature_access:updated"
            assert c["message"]["data"]["feature"] == "fmea"


async def test_patch_unchanged_set_notifies_nobody(client, admin_env, test_db, broadcasts):
    # Same set in and out → empty symmetric_difference → the `if affected:`
    # branch is skipped → zero send_to_user calls.
    client.as_admin()
    await test_db.feature_access.insert_one({
        "feature": "stpa", "emails": ["x@x.test", "y@x.test"],
    })
    r = await client.patch(
        f"{PATCH_BASE}/stpa",
        json={"emails": ["y@x.test", "x@x.test"]},  # same set, different order
    )
    assert r.status_code == 200
    assert [c for c in broadcasts.calls if c["method"] == "send_to_user"] == []


async def test_patch_unknown_feature_400(client, admin_env):
    client.as_admin()
    r = await client.patch(f"{PATCH_BASE}/not_a_feature", json={"emails": []})
    assert r.status_code == 400
    assert "unknown feature" in r.json()["detail"].lower()


async def test_patch_requires_admin(client, admin_env):
    # Default owner identity (not ADMIN_EMAIL) → 403.
    r = await client.patch(f"{PATCH_BASE}/hazop", json={"emails": ["z@x.test"]})
    assert r.status_code == 403


async def test_patch_upserts_when_no_existing_doc(client, admin_env, test_db, broadcasts):
    # No prior doc for 'requirements'. Patch creates it; all new emails count as
    # "added" → each notified.
    client.as_admin()
    r = await client.patch(
        f"{PATCH_BASE}/requirements",
        json={"emails": ["new@x.test"]},
    )
    assert r.status_code == 200
    doc = await test_db.feature_access.find_one({"feature": "requirements"})
    assert doc["emails"] == ["new@x.test"]
    notified = {c["email"] for c in broadcasts.calls if c["method"] == "send_to_user"}
    assert notified == {"new@x.test"}


# ── POST seed-from-env ───────────────────────────────────────────────────────

async def test_seed_from_env_populates_empty_features(client, admin_env, test_db, monkeypatch):
    client.as_admin()
    monkeypatch.setenv("NEXT_PUBLIC_HARA_EMAILS", "h1@x.test, h2@x.test")
    monkeypatch.setenv("NEXT_PUBLIC_HAZOP_EMAILS", "z@x.test")
    r = await client.post(SEED)
    assert r.status_code == 200
    body = r.json()
    assert body["seeded"] >= 2

    hara = await test_db.feature_access.find_one({"feature": "hara"})
    assert sorted(hara["emails"]) == ["h1@x.test", "h2@x.test"]
    hazop = await test_db.feature_access.find_one({"feature": "hazop"})
    assert hazop["emails"] == ["z@x.test"]


async def test_seed_from_env_skips_already_populated(client, admin_env, test_db, monkeypatch):
    client.as_admin()
    # hara already has emails → must be skipped, NOT overwritten by env.
    await test_db.feature_access.insert_one({
        "feature": "hara", "emails": ["existing@x.test"],
    })
    monkeypatch.setenv("NEXT_PUBLIC_HARA_EMAILS", "should@x.test,not@x.test")
    r = await client.post(SEED)
    assert r.status_code == 200
    assert r.json()["skipped"] >= 1
    hara = await test_db.feature_access.find_one({"feature": "hara"})
    assert hara["emails"] == ["existing@x.test"]   # untouched


async def test_seed_from_env_ignores_fta_and_verification_review(
    client, admin_env, test_db, monkeypatch
):
    # fta and verification_review are deliberately absent from env_map — even if
    # someone sets an env var, they must never be seeded from env.
    client.as_admin()
    monkeypatch.setenv("NEXT_PUBLIC_FTA_EMAILS", "ghost@x.test")
    monkeypatch.setenv("NEXT_PUBLIC_VERIFICATION_REVIEW_EMAILS", "ghost@x.test")
    await client.post(SEED)
    assert await test_db.feature_access.find_one({"feature": "fta"}) is None
    assert await test_db.feature_access.find_one({"feature": "verification_review"}) is None


async def test_seed_from_env_empty_var_creates_nothing(client, admin_env, test_db, monkeypatch):
    # An env var that's empty/whitespace → emails == [] → `if not emails: continue`
    # → no doc created, not counted as seeded.
    client.as_admin()
    monkeypatch.setenv("NEXT_PUBLIC_REQUIREMENTS_EMAILS", "   ")
    r = await client.post(SEED)
    assert r.status_code == 200
    assert await test_db.feature_access.find_one({"feature": "requirements"}) is None


async def test_seed_requires_admin(client, admin_env):
    r = await client.post(SEED)  # default owner, not as_admin()
    assert r.status_code == 403