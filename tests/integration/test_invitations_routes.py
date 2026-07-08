# tests/integration/test_invitations_routes.py

"""
Integration tests for app.api.v1.invitations (Docker: MongoDB testcontainer).

Routes:
  POST /invitations/{id}/accept   guard order, dual-collection positional update,
                                  member:accepted broadcast
  POST /invitations/{id}/reject   $pull member, member:rejected broadcast
  GET  /invitations               pending list, in-PYTHON expiry filter

EMAIL DOMAIN: `.dev`, not `.test` — swept for whole-suite consistency (member
entries created here flow into EmailStr-validated member responses elsewhere).

Source facts pinned:
  - ACCEPT GUARD ORDER: not-found → not-for-you(email) → already-processed
    (status != pending) → expired. Email mismatch 403s BEFORE expiry is checked.
  - DUAL-COLLECTION COUPLING: accept's update matches BOTH _id AND
    members.invitationId. The invitation doc AND a matching pending member entry
    (same invitationId) must both exist, or modified_count==0 → 404
    "not found in project". Faithful seeds carry both.
  - expiresAt MUST be a datetime (utcnow() > expiresAt comparison; string → 500).
  - ACCEPT resolves get_mongo_user_id for the accepting user → that identity is
    seeded in `users`. We accept AS the invited user (not the owner) via as_user.
"""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

pytestmark = pytest.mark.integration

INV_BASE = "/api/v1/invitations"

INVITEE_EMAIL = "invitee@x.dev"
INVITEE_SB = "sb-invitee"


async def _seed_invite_pair(
    test_db, seed_project, owner_id,
    *, invitation_id="inv-tok-1", status="pending",
    role="editor", expires_in_days=7, invitee_email=INVITEE_EMAIL,
):
    """
    Seed the invitation doc AND a matching member entry on the project, both
    carrying the same invitationId — mirrors what POST /members produces.
    Returns (project_doc, invitation_id).
    """
    now = datetime.utcnow()
    project = await seed_project(
        owner_id,
        owner_email="owner-of-inv@x.dev",
        members=[
            {"userId": owner_id, "email": "owner-of-inv@x.dev",
             "role": "admin", "status": "accepted"},
            {"userId": None, "email": invitee_email, "role": role,
             "status": status, "invitationId": invitation_id,
             "invitedAt": now, "acceptedAt": None},
        ],
    )
    await test_db.invitations.insert_one({
        "invitationId": invitation_id,
        "projectId": str(project["_id"]),
        "projectName": project["name"],
        "inviterName": "Owner",
        "inviterEmail": "owner-of-inv@x.dev",
        "email": invitee_email,
        "role": role,
        "createdAt": now,
        "expiresAt": now + timedelta(days=expires_in_days),
        "status": status,
    })
    return project, invitation_id


# ── POST accept ──────────────────────────────────────────────────────────────

async def test_accept_invitation_success(
    client, seed_user, seed_project, test_db, broadcasts
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    invitee_uid = await seed_user(INVITEE_EMAIL, INVITEE_SB)
    project, inv_id = await _seed_invite_pair(test_db, seed_project, owner)

    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/{inv_id}/accept")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["projectId"] == str(project["_id"])

    # Member entry updated: status accepted, userId stamped, acceptedAt set.
    doc = await test_db.projects.find_one({"_id": project["_id"]})
    member = next(m for m in doc["members"] if m["email"] == INVITEE_EMAIL)
    assert member["status"] == "accepted"
    assert member["userId"] == invitee_uid
    assert member["acceptedAt"] is not None

    # Invitation doc flipped to accepted.
    inv = await test_db.invitations.find_one({"invitationId": inv_id})
    assert inv["status"] == "accepted"

    # Broadcast carries the invited role.
    data = broadcasts.data_of("member:accepted")
    assert data["email"] == INVITEE_EMAIL
    assert data["role"] == "editor"
    assert data["projectId"] == str(project["_id"])


async def test_accept_missing_invitation_404(client):
    r = await client.post(f"{INV_BASE}/does-not-exist/accept")
    assert r.status_code == 404


async def test_accept_wrong_user_forbidden_before_expiry(
    client, seed_user, seed_project, test_db
):
    # Invitation is for INVITEE_EMAIL, but we accept as the default owner. The
    # email-mismatch 403 must fire — and it fires BEFORE the expiry check, so
    # even an expired invite for someone else returns 403, not 400-expired.
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    _, inv_id = await _seed_invite_pair(
        test_db, seed_project, owner, expires_in_days=-1,  # already expired
    )
    # Current identity = default owner (owner@slik.dev), not the invitee.
    r = await client.post(f"{INV_BASE}/{inv_id}/accept")
    assert r.status_code == 403
    assert "not for you" in r.json()["detail"].lower()


async def test_accept_already_processed_400(
    client, seed_user, seed_project, test_db
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    _, inv_id = await _seed_invite_pair(
        test_db, seed_project, owner, status="accepted"
    )
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/{inv_id}/accept")
    assert r.status_code == 400
    assert "already accepted" in r.json()["detail"].lower()


async def test_accept_expired_400(
    client, seed_user, seed_project, test_db
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    _, inv_id = await _seed_invite_pair(
        test_db, seed_project, owner, expires_in_days=-1
    )
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/{inv_id}/accept")
    assert r.status_code == 400
    assert "expired" in r.json()["detail"].lower()


async def test_accept_invitation_not_in_project_404(
    client, seed_user, test_db, broadcasts
):
    # Invitation doc exists and is valid, but NO project has a member with that
    # invitationId → the positional update matches nothing → modified_count 0 →
    # 404 "not found in project". This is the dual-collection coupling failing.
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    now = datetime.utcnow()
    orphan_project_id = str(ObjectId())
    await test_db.invitations.insert_one({
        "invitationId": "orphan-inv",
        "projectId": orphan_project_id,
        "projectName": "Ghost",
        "inviterName": "X", "inviterEmail": "x@x.dev",
        "email": INVITEE_EMAIL, "role": "editor",
        "createdAt": now, "expiresAt": now + timedelta(days=7),
        "status": "pending",
    })
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/orphan-inv/accept")
    assert r.status_code == 404
    assert "not found in project" in r.json()["detail"].lower()
    # No broadcast on the failed accept.
    assert broadcasts.of_type("member:accepted") == []


# ── POST reject ──────────────────────────────────────────────────────────────

async def test_reject_invitation_pulls_member_and_broadcasts(
    client, seed_user, seed_project, test_db, broadcasts
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    project, inv_id = await _seed_invite_pair(test_db, seed_project, owner)
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/{inv_id}/reject")
    assert r.status_code == 200
    assert r.json()["success"] is True

    # Member pulled from project.
    doc = await test_db.projects.find_one({"_id": project["_id"]})
    assert all(m["email"] != INVITEE_EMAIL for m in doc["members"])

    # Invitation flipped to rejected.
    inv = await test_db.invitations.find_one({"invitationId": inv_id})
    assert inv["status"] == "rejected"

    data = broadcasts.data_of("member:rejected")
    assert data["email"] == INVITEE_EMAIL
    assert data["projectId"] == str(project["_id"])


async def test_reject_missing_invitation_404(client):
    r = await client.post(f"{INV_BASE}/nope/reject")
    assert r.status_code == 404


async def test_reject_wrong_user_forbidden(
    client, seed_user, seed_project, test_db
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    _, inv_id = await _seed_invite_pair(test_db, seed_project, owner)
    # Accept as default owner, not the invitee → 403.
    r = await client.post(f"{INV_BASE}/{inv_id}/reject")
    assert r.status_code == 403
    assert "not for you" in r.json()["detail"].lower()


async def test_reject_already_processed_400(
    client, seed_user, seed_project, test_db
):
    owner = await seed_user("owner-of-inv@x.dev", "sb-owner-inv")
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    _, inv_id = await _seed_invite_pair(
        test_db, seed_project, owner, status="rejected"
    )
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.post(f"{INV_BASE}/{inv_id}/reject")
    assert r.status_code == 400
    assert "already rejected" in r.json()["detail"].lower()


# ── GET list ─────────────────────────────────────────────────────────────────

async def test_list_pending_invitations(client, seed_user, test_db):
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    now = datetime.utcnow()
    await test_db.invitations.insert_one({
        "invitationId": "inv-a",
        "projectId": str(ObjectId()),
        "projectName": "Alpha",
        "inviterName": "Boss", "inviterEmail": "boss@x.dev",
        "email": INVITEE_EMAIL, "role": "editor",
        "createdAt": now, "expiresAt": now + timedelta(days=7),
        "status": "pending",
    })
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.get(INV_BASE)
    assert r.status_code == 200
    invites = r.json()["invitations"]
    assert len(invites) == 1
    assert invites[0]["invitationId"] == "inv-a"
    assert invites[0]["projectName"] == "Alpha"
    # Datetimes serialized to ISO strings.
    assert isinstance(invites[0]["createdAt"], str)
    assert isinstance(invites[0]["expiresAt"], str)


async def test_list_excludes_expired_invitations(client, seed_user, test_db):
    # Expiry is filtered in Python AFTER the status:pending query — an expired
    # pending invite is fetched then dropped in the loop.
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    now = datetime.utcnow()
    await test_db.invitations.insert_many([
        {"invitationId": "live", "projectId": str(ObjectId()),
         "projectName": "Live", "inviterName": "B", "inviterEmail": "b@x.dev",
         "email": INVITEE_EMAIL, "role": "editor",
         "createdAt": now, "expiresAt": now + timedelta(days=3),
         "status": "pending"},
        {"invitationId": "dead", "projectId": str(ObjectId()),
         "projectName": "Dead", "inviterName": "B", "inviterEmail": "b@x.dev",
         "email": INVITEE_EMAIL, "role": "editor",
         "createdAt": now, "expiresAt": now - timedelta(days=1),
         "status": "pending"},
    ])
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.get(INV_BASE)
    ids = {i["invitationId"] for i in r.json()["invitations"]}
    assert ids == {"live"}


async def test_list_excludes_non_pending(client, seed_user, test_db):
    # The query filters status:pending — accepted/rejected never returned.
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    now = datetime.utcnow()
    await test_db.invitations.insert_one({
        "invitationId": "done", "projectId": str(ObjectId()),
        "projectName": "Done", "inviterName": "B", "inviterEmail": "b@x.dev",
        "email": INVITEE_EMAIL, "role": "editor",
        "createdAt": now, "expiresAt": now + timedelta(days=7),
        "status": "accepted",
    })
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.get(INV_BASE)
    assert r.json()["invitations"] == []


async def test_list_empty_for_user_with_no_invites(client, seed_user):
    await seed_user(INVITEE_EMAIL, INVITEE_SB)
    client.as_user(INVITEE_EMAIL, INVITEE_SB)
    r = await client.get(INV_BASE)
    assert r.json()["invitations"] == []