# tests/integration/test_projects_routes.py

"""
Integration tests for app.api.v1.projects (Docker: MongoDB testcontainer).

First DB-backed file — also exercises the full `client` wiring:
  - app.db.database monkeypatched to the per-test DB (the one seam)
  - REAL get_mongo_user_id resolving the seeded owner against the container
  - broadcast recorder asserting project:* events

Route coverage:
  GET  /projects              list (owner + accepted-member via $or), sort
  GET  /projects/{id}         single, access guard, bad-id 400, missing 404
  POST /projects              create → owner auto-added as admin member
  PATCH /projects/{id}        admin/editor update + broadcast, reviewer 403
  DELETE /projects/{id}       owner-only delete + broadcast, non-owner 403

Plus the userId-ASYMMETRY characterization test: the $or in get_all_projects
must match BOTH {userId: ObjectId} (owner) AND {members.userId: str,
status: accepted} (member) against live Mongo. If storage types are ever
unified, this is the early-warning.
"""

import pytest
from bson import ObjectId

pytestmark = pytest.mark.integration

BASE = "/api/v1/projects"


# ── GET /projects (list) ────────────────────────────────────────────────────────

async def test_list_empty_when_no_projects(client):
    r = await client.get(BASE)
    assert r.status_code == 200
    body = r.json()
    assert body == {"projects": [], "total": 0}


async def test_list_returns_owned_project(client, seed_project):
    await seed_project(client.owner_id, name="Owned")
    r = await client.get(BASE)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["projects"][0]["name"] == "Owned"
    assert body["projects"][0]["isOwner"] is True
    assert body["projects"][0]["userRole"] == "admin"


async def test_list_returns_project_where_user_is_accepted_member(
    client, seed_user, seed_project
):
    # Another user owns it; the current owner-identity is an ACCEPTED member.
    other_owner = await seed_user("boss@x.test", "sb-boss")
    await seed_project(
        other_owner,
        name="Shared",
        owner_email="boss@x.test",
        members=[
            {"userId": other_owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "editor", "status": "accepted"},
        ],
    )
    r = await client.get(BASE)
    body = r.json()
    assert body["total"] == 1
    proj = body["projects"][0]
    assert proj["name"] == "Shared"
    assert proj["isOwner"] is False
    assert proj["userRole"] == "editor"


async def test_list_excludes_project_where_membership_pending(
    client, seed_user, seed_project
):
    # $elemMatch requires status == "accepted" — a pending invite must NOT list.
    other_owner = await seed_user("boss@x.test", "sb-boss")
    await seed_project(
        other_owner,
        owner_email="boss@x.test",
        members=[
            {"userId": other_owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "reviewer", "status": "pending"},
        ],
    )
    r = await client.get(BASE)
    assert r.json()["total"] == 0


async def test_list_or_query_matches_both_owner_and_member_forms(
    client, seed_user, seed_project
):
    # CHARACTERIZATION of the userId asymmetry against live Mongo:
    #   owned:  {userId: ObjectId(owner)}      matched by the ObjectId arm
    #   shared: {members.userId: str, accepted} matched by the $elemMatch arm
    # Both must return for the same user in ONE query.
    await seed_project(client.owner_id, name="Owned")

    other_owner = await seed_user("boss@x.test", "sb-boss")
    await seed_project(
        other_owner,
        name="Shared",
        owner_email="boss@x.test",
        members=[
            {"userId": other_owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "editor", "status": "accepted"},
        ],
    )

    r = await client.get(BASE)
    body = r.json()
    assert body["total"] == 2
    names = {p["name"] for p in body["projects"]}
    assert names == {"Owned", "Shared"}


async def test_list_sorted_by_created_desc(client, test_db, seed_project):
    # Two projects, second created later → appears first (sort createdAt -1).
    from datetime import datetime, timedelta
    p1 = await seed_project(client.owner_id, name="First")
    p2 = await seed_project(client.owner_id, name="Second")
    # Force distinct createdAt ordering deterministically.
    await test_db.projects.update_one(
        {"_id": p1["_id"]}, {"$set": {"createdAt": datetime(2025, 1, 1)}}
    )
    await test_db.projects.update_one(
        {"_id": p2["_id"]}, {"$set": {"createdAt": datetime(2025, 6, 1)}}
    )
    r = await client.get(BASE)
    names = [p["name"] for p in r.json()["projects"]]
    assert names == ["Second", "First"]


# ── GET /projects/{id} (single) ──────────────────────────────────────────────────

async def test_get_single_project_as_owner(client, seed_project):
    p = await seed_project(client.owner_id, name="Solo")
    r = await client.get(f"{BASE}/{p['_id']}")
    assert r.status_code == 200
    assert r.json()["project"]["name"] == "Solo"


async def test_get_single_invalid_id_returns_400(client):
    r = await client.get(f"{BASE}/not-an-objectid")
    assert r.status_code == 400
    assert "invalid" in r.json()["detail"].lower()


async def test_get_single_missing_returns_404(client):
    r = await client.get(f"{BASE}/{ObjectId()}")
    assert r.status_code == 404


async def test_get_single_access_denied_for_stranger(
    client, seed_user, seed_project
):
    # A project owned by someone else, current user not a member → 403.
    other_owner = await seed_user("boss@x.test", "sb-boss")
    p = await seed_project(
        other_owner, owner_email="boss@x.test",
        members=[{"userId": other_owner, "email": "boss@x.test",
                  "role": "admin", "status": "accepted"}],
    )
    r = await client.get(f"{BASE}/{p['_id']}")
    assert r.status_code == 403


# ── POST /projects (create) ──────────────────────────────────────────────────────

async def test_create_project_adds_owner_as_admin_member(client, test_db):
    r = await client.post(BASE, json={"name": "New", "description": "d"})
    assert r.status_code == 201
    body = r.json()
    assert body["name"] == "New"
    assert body["isOwner"] is True
    assert body["userRole"] == "admin"

    # Persisted shape: top-level userId ObjectId, owner in members[] as accepted admin.
    doc = await test_db.projects.find_one({"_id": ObjectId(body["id"])})
    assert isinstance(doc["userId"], ObjectId)
    assert str(doc["userId"]) == client.owner_id
    assert len(doc["members"]) == 1
    m = doc["members"][0]
    assert m["userId"] == client.owner_id     # STRING in members[]
    assert m["role"] == "admin"
    assert m["status"] == "accepted"


async def test_create_project_defaults_description_empty(client, test_db):
    r = await client.post(BASE, json={"name": "NoDesc"})
    assert r.status_code == 201
    assert r.json()["description"] == ""


async def test_create_project_rejects_blank_name(client):
    # ProjectCreate name has min_length=1 → 422.
    r = await client.post(BASE, json={"name": ""})
    assert r.status_code == 422


# ── PATCH /projects/{id} (update) ────────────────────────────────────────────────

async def test_update_project_as_admin_broadcasts(client, seed_project, broadcasts):
    p = await seed_project(client.owner_id, name="Before")
    r = await client.patch(f"{BASE}/{p['_id']}", json={"name": "After"})
    assert r.status_code == 200
    assert r.json()["project"]["name"] == "After"

    data = broadcasts.data_of("project:updated")
    assert data is not None
    assert data["name"] == "After"
    assert data["projectId"] == str(p["_id"])
    assert data["updatedBy"] == client.owner_email


async def test_update_project_partial_only_description(client, seed_project):
    p = await seed_project(client.owner_id, name="Keep", description="old")
    r = await client.patch(f"{BASE}/{p['_id']}", json={"description": "new"})
    assert r.status_code == 200
    proj = r.json()["project"]
    assert proj["name"] == "Keep"          # untouched
    assert proj["description"] == "new"


async def test_update_project_as_editor_allowed(
    client, seed_user, seed_project
):
    owner = await seed_user("boss@x.test", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.test",
        members=[
            {"userId": owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "editor", "status": "accepted"},
        ],
    )
    r = await client.patch(f"{BASE}/{p['_id']}", json={"name": "EditorEdit"})
    assert r.status_code == 200


async def test_update_project_as_reviewer_forbidden(
    client, seed_user, seed_project, broadcasts
):
    owner = await seed_user("boss@x.test", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.test",
        members=[
            {"userId": owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "reviewer", "status": "accepted"},
        ],
    )
    r = await client.patch(f"{BASE}/{p['_id']}", json={"name": "Nope"})
    assert r.status_code == 403
    # No broadcast on a rejected update.
    assert broadcasts.of_type("project:updated") == []


# ── DELETE /projects/{id} ─────────────────────────────────────────────────────────

async def test_delete_project_as_owner_broadcasts(client, seed_project, broadcasts, test_db):
    p = await seed_project(client.owner_id)
    r = await client.delete(f"{BASE}/{p['_id']}")
    assert r.status_code == 200
    assert r.json()["success"] is True
    # Gone from DB.
    assert await test_db.projects.find_one({"_id": p["_id"]}) is None
    # Broadcast fired.
    data = broadcasts.data_of("project:deleted")
    assert data["projectId"] == str(p["_id"])
    assert data["deletedBy"] == client.owner_email


async def test_delete_project_non_owner_forbidden(
    client, seed_user, seed_project, test_db
):
    # An ACCEPTED admin member who is NOT the top-level owner cannot delete —
    # delete gates on str(project.userId) == mongo_user_id, not on role.
    owner = await seed_user("boss@x.test", "sb-boss")
    p = await seed_project(
        owner, owner_email="boss@x.test",
        members=[
            {"userId": owner, "email": "boss@x.test",
             "role": "admin", "status": "accepted"},
            {"userId": client.owner_id, "email": client.owner_email,
             "role": "admin", "status": "accepted"},
        ],
    )
    r = await client.delete(f"{BASE}/{p['_id']}")
    assert r.status_code == 403
    # Still present.
    assert await test_db.projects.find_one({"_id": p["_id"]}) is not None


async def test_delete_missing_project_404(client):
    r = await client.delete(f"{BASE}/{ObjectId()}")
    assert r.status_code == 404