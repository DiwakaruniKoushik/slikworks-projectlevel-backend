# tests/integration/test_members_routes.py

"""
Integration tests for app.api.v1.members (Docker: MongoDB testcontainer).

Routes:
  GET    /projects/{id}/members            list, access guard
  POST   /projects/{id}/members            invite (admin-only), role validation,
                                           MAX_MEMBERS cap, duplicate guard,
                                           member:added broadcast + datetime→iso
  DELETE /projects/{id}/members/{email}    remove (admin-only), last-admin guard,
                                           member:removed broadcast
  PATCH  /projects/{id}/members/{email}    change role (admin-only),
                                           last-admin demotion guard,
                                           member:role_changed broadcast

EMAIL DOMAIN: all test emails use `.dev`, NOT `.test`. AddMemberRequest.email and
Member.email are EmailStr, and email-validator REJECTS the `.test` TLD as
special-use/reserved (→ 422 on request bodies, ResponseValidationError on
serialization). `.dev` is a real delegated TLD and validates cleanly.

Source constraints pinned:
  - INVITER MUST EXIST in db.users: add_project_member looks up
    db.users.find_one({_id: ObjectId(mongo_user_id)}) to build the invitation
    doc. The client fixture seeds the owner into users, so we always invite AS
    the seeded owner. (A non-seeded inviter → inviter is None → 500; that's not
    a bug — the real get_mongo_user_id creates the user first in the live flow.)
  - INVITE REJECTS role="admin": only editor/reviewer are valid invite roles.
  - VALIDATION ORDER: role check precedes project lookup; MAX_MEMBERS precedes
    duplicate-email check.

NOT tested (uncovered defensive branch, matches HAZOP triage): change_role's
`modified_count == 0 → 500`. Unreachable for a matched member because updatedAt
always changes → modified_count >= 1. Left uncovered by design.
"""

import pytest
from bson import ObjectId

pytestmark = pytest.mark.integration

BASE = "/api/v1/projects"


def _admin_member(uid, email):
    return {"userId": uid, "email": email, "role": "admin", "status": "accepted"}


# ── GET members ──────────────────────────────────────────────────────────────

async def test_list_members_as_owner(client, seed_project):
    p = await seed_project(client.owner_id)
    r = await client.get(f"{BASE}/{p['_id']}/members")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["maxMembers"] == 5
    assert body["members"][0]["email"] == client.owner_email
    assert body["members"][0]["role"] == "admin"


async def test_list_members_invalid_project_id_400(client):
    r = await client.get(f"{BASE}/not-an-id/members")
    assert r.status_code == 400


async def test_list_members_missing_project_404(client):
    r = await client.get(f"{BASE}/{ObjectId()}/members")
    assert r.status_code == 404


async def test_list_members_stranger_forbidden(client, seed_user, seed_project):
    owner = await seed_user("boss@x.dev", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.dev",
        members=[_admin_member(owner, "boss@x.dev")],
    )
    r = await client.get(f"{BASE}/{p['_id']}/members")
    assert r.status_code == 403


# ── POST invite ──────────────────────────────────────────────────────────────

async def test_invite_member_as_admin_broadcasts_and_persists(
    client, seed_project, broadcasts, test_db
):
    p = await seed_project(client.owner_id)  # owner is seeded accepted admin
    r = await client.post(
        f"{BASE}/{p['_id']}/members",
        json={"email": "new@x.dev", "role": "editor"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "new@x.dev"
    assert body["role"] == "editor"
    assert body["status"] == "pending"

    # Member pushed onto project.
    doc = await test_db.projects.find_one({"_id": p["_id"]})
    emails = {m["email"] for m in doc["members"]}
    assert "new@x.dev" in emails

    # Invitation doc created.
    inv = await test_db.invitations.find_one({"email": "new@x.dev"})
    assert inv is not None
    assert inv["projectId"] == str(p["_id"])
    assert inv["role"] == "editor"
    assert inv["status"] == "pending"
    # inviterName/email resolved from the seeded owner user doc.
    assert inv["inviterEmail"] == client.owner_email

    # member:added broadcast with datetimes serialized to ISO strings (not raw
    # datetime, which would fail json.dumps in the manager).
    data = broadcasts.data_of("member:added")
    assert data["projectId"] == str(p["_id"])
    assert data["invitedBy"] == client.owner_email
    m = data["member"]
    assert m["email"] == "new@x.dev"
    # invitedAt is an ISO string or None — must be JSON-safe.
    assert m["invitedAt"] is None or isinstance(m["invitedAt"], str)
    assert m["acceptedAt"] is None


async def test_invite_rejects_admin_role(client, seed_project):
    # Only editor/reviewer are valid invite roles — admin is rejected. NOTE:
    # AddMemberRequest.role is Literal['admin','editor','reviewer'], so "admin"
    # IS a valid Literal → passes Pydantic → reaches the route's own check →
    # route returns 400. (An out-of-Literal value would be 422 instead.)
    p = await seed_project(client.owner_id)
    r = await client.post(
        f"{BASE}/{p['_id']}/members",
        json={"email": "x@x.dev", "role": "admin"},
    )
    assert r.status_code == 400
    assert "editor or reviewer" in r.json()["detail"].lower()


async def test_invite_invalid_role_rejected_before_project_lookup(client):
    # Role validation precedes project lookup: role="admin" (valid Literal, but
    # not invitable) on a NONEXISTENT project still 400s on the role, not 404 on
    # the project. Proves the route's own 400 fires before its project lookup.
    r = await client.post(
        f"{BASE}/{ObjectId()}/members",
        json={"email": "x@x.dev", "role": "admin"},
    )
    assert r.status_code == 400   # role rejected before the 404 project lookup


async def test_invite_non_admin_caller_forbidden(
    client, seed_user, seed_project, broadcasts
):
    owner = await seed_user("boss@x.dev", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.dev",
        members=[
            _admin_member(owner, "boss@x.dev"),
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "editor", "status": "accepted"},
        ],
    )
    # Current identity is an accepted EDITOR — not admin → 403.
    r = await client.post(
        f"{BASE}/{p['_id']}/members",
        json={"email": "new@x.dev", "role": "reviewer"},
    )
    assert r.status_code == 403
    assert broadcasts.of_type("member:added") == []


async def test_invite_duplicate_email_rejected(client, seed_project):
    p = await seed_project(client.owner_id)
    # Owner's own email already in members → duplicate guard 400.
    r = await client.post(
        f"{BASE}/{p['_id']}/members",
        json={"email": client.owner_email, "role": "editor"},
    )
    assert r.status_code == 400
    assert "already a member" in r.json()["detail"].lower()


async def test_invite_respects_max_members_cap(client, seed_project):
    # Fill to MAX_MEMBERS (5): owner + 4 others, all accepted. 6th invite → 400.
    extra = [
        {"userId": str(ObjectId()), "email": f"m{i}@x.dev",
         "role": "editor", "status": "accepted"}
        for i in range(4)
    ]
    p = await seed_project(
        client.owner_id,
        members=[_admin_member(client.owner_id, client.owner_email), *extra],
    )
    r = await client.post(
        f"{BASE}/{p['_id']}/members",
        json={"email": "overflow@x.dev", "role": "editor"},
    )
    assert r.status_code == 400
    assert "maximum" in r.json()["detail"].lower()


# ── DELETE remove ────────────────────────────────────────────────────────────

async def test_remove_member_as_admin_broadcasts(
    client, seed_project, broadcasts, test_db
):
    p = await seed_project(
        client.owner_id,
        members=[
            _admin_member(client.owner_id, client.owner_email),
            {"userId": str(ObjectId()), "email": "gone@x.dev",
             "role": "editor", "status": "accepted"},
        ],
    )
    r = await client.delete(f"{BASE}/{p['_id']}/members/gone@x.dev")
    assert r.status_code == 200
    assert r.json()["success"] is True

    doc = await test_db.projects.find_one({"_id": p["_id"]})
    assert all(m["email"] != "gone@x.dev" for m in doc["members"])

    data = broadcasts.data_of("member:removed")
    assert data["email"] == "gone@x.dev"
    assert data["removedBy"] == client.owner_email


async def test_remove_nonexistent_member_404(client, seed_project):
    p = await seed_project(client.owner_id)
    r = await client.delete(f"{BASE}/{p['_id']}/members/ghost@x.dev")
    assert r.status_code == 404


async def test_remove_last_admin_forbidden(client, seed_project):
    # Owner is the sole accepted admin — removing them trips the last-admin guard.
    p = await seed_project(client.owner_id)  # single admin member
    r = await client.delete(f"{BASE}/{p['_id']}/members/{client.owner_email}")
    assert r.status_code == 400
    assert "last admin" in r.json()["detail"].lower()


async def test_remove_non_last_admin_allowed(client, seed_project, test_db):
    # Two accepted admins → removing one is fine (count > 1).
    p = await seed_project(
        client.owner_id,
        members=[
            _admin_member(client.owner_id, client.owner_email),
            {"userId": str(ObjectId()), "email": "admin2@x.dev",
             "role": "admin", "status": "accepted"},
        ],
    )
    r = await client.delete(f"{BASE}/{p['_id']}/members/admin2@x.dev")
    assert r.status_code == 200


async def test_remove_member_non_admin_caller_forbidden(
    client, seed_user, seed_project
):
    owner = await seed_user("boss@x.dev", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.dev",
        members=[
            _admin_member(owner, "boss@x.dev"),
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "reviewer", "status": "accepted"},
            {"userId": str(ObjectId()), "email": "victim@x.dev",
             "role": "editor", "status": "accepted"},
        ],
    )
    # Reviewer trying to remove someone → 403.
    r = await client.delete(f"{BASE}/{p['_id']}/members/victim@x.dev")
    assert r.status_code == 403


# ── PATCH change role ────────────────────────────────────────────────────────

async def test_change_role_as_admin_broadcasts(
    client, seed_project, broadcasts, test_db
):
    p = await seed_project(
        client.owner_id,
        members=[
            _admin_member(client.owner_id, client.owner_email),
            {"userId": str(ObjectId()), "email": "target@x.dev",
             "role": "reviewer", "status": "accepted"},
        ],
    )
    r = await client.patch(
        f"{BASE}/{p['_id']}/members/target@x.dev",
        json={"newRole": "editor"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["newRole"] == "editor"
    assert body["email"] == "target@x.dev"

    doc = await test_db.projects.find_one({"_id": p["_id"]})
    target = next(m for m in doc["members"] if m["email"] == "target@x.dev")
    assert target["role"] == "editor"

    data = broadcasts.data_of("member:role_changed")
    assert data["email"] == "target@x.dev"
    assert data["newRole"] == "editor"
    assert data["changedBy"] == client.owner_email


async def test_change_role_nonexistent_member_404(client, seed_project):
    p = await seed_project(client.owner_id)
    r = await client.patch(
        f"{BASE}/{p['_id']}/members/ghost@x.dev",
        json={"newRole": "editor"},
    )
    assert r.status_code == 404


async def test_change_role_demote_last_admin_forbidden(client, seed_project):
    # Sole accepted admin (owner) → demoting to editor trips the guard.
    p = await seed_project(client.owner_id)
    r = await client.patch(
        f"{BASE}/{p['_id']}/members/{client.owner_email}",
        json={"newRole": "editor"},
    )
    assert r.status_code == 400
    assert "last admin" in r.json()["detail"].lower()


async def test_change_role_promote_to_admin_allowed(client, seed_project, test_db):
    p = await seed_project(
        client.owner_id,
        members=[
            _admin_member(client.owner_id, client.owner_email),
            {"userId": str(ObjectId()), "email": "rising@x.dev",
             "role": "editor", "status": "accepted"},
        ],
    )
    r = await client.patch(
        f"{BASE}/{p['_id']}/members/rising@x.dev",
        json={"newRole": "admin"},
    )
    assert r.status_code == 200
    doc = await test_db.projects.find_one({"_id": p["_id"]})
    rising = next(m for m in doc["members"] if m["email"] == "rising@x.dev")
    assert rising["role"] == "admin"


async def test_change_role_non_admin_caller_forbidden(
    client, seed_user, seed_project
):
    owner = await seed_user("boss@x.dev", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.dev",
        members=[
            _admin_member(owner, "boss@x.dev"),
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "editor", "status": "accepted"},
            {"userId": str(ObjectId()), "email": "target@x.dev",
             "role": "reviewer", "status": "accepted"},
        ],
    )
    r = await client.patch(
        f"{BASE}/{p['_id']}/members/target@x.dev",
        json={"newRole": "admin"},
    )
    assert r.status_code == 403