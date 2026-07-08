# tests/test_format_helpers.py

"""
Pure-function unit tests for the two dict-in/dict-out formatters. No DB, no app.

  format_member  (app.api.v1.members)  — .get() fallbacks (the invitedBy
                 KeyError-hardening), required email+role, status default.
  format_project (app.api.v1.projects) — the userId ObjectId-vs-str role
                 resolution, the three-way userRole precedence, hasAnalysis
                 defensive reads, datetime→isoformat.

Neither formatter does access control — format_project is display-only and
returns userRole="reviewer" for a stranger rather than raising. The ROUTES
guard access before calling these; that's tested in the integration tier.
"""

import pytest
from bson import ObjectId

from app.api.v1.members import format_member
from app.api.v1.projects import format_project


# ── format_member ───────────────────────────────────────────────────────────────

def test_member_full_doc_maps_all_fields():
    m = {
        "email": "u@x.test",
        "userId": "uid-1",
        "role": "editor",
        "invitedAt": "2025-01-01T00:00:00",
        "invitedBy": "inviter-id",
        "acceptedAt": "2025-01-02T00:00:00",
        "status": "accepted",
        "invitationId": "inv-1",
    }
    out = format_member(m)
    assert out == {
        "email": "u@x.test",
        "userId": "uid-1",
        "role": "editor",
        "invitedAt": "2025-01-01T00:00:00",
        "invitedBy": "inviter-id",
        "acceptedAt": "2025-01-02T00:00:00",
        "status": "accepted",
        "invitationId": "inv-1",
    }


def test_member_minimal_doc_uses_get_fallbacks():
    # Only the two HARD-required keys (email, role) present. Everything else must
    # fall back via .get() — this is the invitedBy KeyError-hardening. A pre-fix
    # member["invitedBy"] would KeyError here.
    m = {"email": "u@x.test", "role": "reviewer"}
    out = format_member(m)
    assert out["email"] == "u@x.test"
    assert out["role"] == "reviewer"
    assert out["userId"] is None
    assert out["invitedAt"] is None
    assert out["invitedBy"] is None
    assert out["acceptedAt"] is None
    assert out["invitationId"] is None
    # status defaults to "pending" specifically (not None).
    assert out["status"] == "pending"


def test_member_status_default_is_pending():
    m = {"email": "u@x.test", "role": "admin"}  # no status
    assert format_member(m)["status"] == "pending"


@pytest.mark.parametrize("missing", ["email", "role"])
def test_member_missing_required_key_raises(missing):
    # email and role are hard `member[...]` accesses — absence is a KeyError,
    # by design (a member with no email/role is a corrupt doc, fail loud).
    m = {"email": "u@x.test", "role": "editor"}
    del m[missing]
    with pytest.raises(KeyError):
        format_member(m)


# ── format_project: owner detection (ObjectId top-level) ───────────────────────

def _proj(**over):
    """Minimal project doc; override any field."""
    base = {
        "_id": ObjectId(),
        "name": "P",
        "description": "d",
        "userId": ObjectId(),      # top-level owner id — stored as ObjectId
        "members": [],
        "hasAnalysis": {},
    }
    base.update(over)
    return base


def test_project_owner_detected_via_str_of_objectid():
    owner_oid = ObjectId()
    p = _proj(userId=owner_oid)
    # Route passes mongo_user_id as the hex string; owner check does
    # str(project["userId"]) == mongo_user_id.
    out = format_project(p, str(owner_oid))
    assert out["isOwner"] is True
    assert out["ownerId"] == str(owner_oid)
    # Owner not present in members[] → userRole falls back to "admin".
    assert out["userRole"] == "admin"


def test_project_non_owner_non_member_is_reviewer_not_error():
    # A stranger: not owner, not in members. format_project does NOT guard
    # access — it returns userRole="reviewer" (display default). The ROUTE
    # rejects the stranger before this is ever called.
    p = _proj(userId=ObjectId(), members=[])
    out = format_project(p, str(ObjectId()))  # some unrelated user id
    assert out["isOwner"] is False
    assert out["userRole"] == "reviewer"


# ── format_project: member role resolution (str members[].userId) ──────────────

def test_project_accepted_member_role_wins():
    uid = str(ObjectId())
    p = _proj(
        userId=ObjectId(),   # someone else owns it
        members=[{"userId": uid, "email": "m@x.test",
                  "role": "editor", "status": "accepted"}],
    )
    out = format_project(p, uid)
    # members[].userId is a raw string, compared with == (no str()).
    assert out["isOwner"] is False
    assert out["userRole"] == "editor"


def test_project_pending_member_does_not_count_as_member_role():
    # The member lookup filters status == "accepted". A pending member is NOT
    # matched → falls through to the owner/reviewer branch. Here: not owner →
    # "reviewer".
    uid = str(ObjectId())
    p = _proj(
        userId=ObjectId(),
        members=[{"userId": uid, "email": "m@x.test",
                  "role": "editor", "status": "pending"}],
    )
    out = format_project(p, uid)
    assert out["userRole"] == "reviewer"


def test_project_owner_who_is_also_accepted_member_uses_member_role():
    # Owner AND an accepted member entry — member["role"] wins over the
    # is_owner "admin" fallback because the member branch is checked first.
    owner_oid = ObjectId()
    uid = str(owner_oid)
    p = _proj(
        userId=owner_oid,
        members=[{"userId": uid, "email": "o@x.test",
                  "role": "admin", "status": "accepted"}],
    )
    out = format_project(p, uid)
    assert out["isOwner"] is True
    assert out["userRole"] == "admin"


# ── format_project: hasAnalysis defensive reads ────────────────────────────────

def test_project_hasAnalysis_missing_entirely_defaults_all_false():
    p = _proj()
    p.pop("hasAnalysis", None)  # doc predates the field
    out = format_project(p, str(ObjectId()))
    assert out["hasAnalysis"] == {
        "fmea": False, "fmeda": False, "fta": False,
        "sotif": False, "hara": False,
    }


def test_project_hasAnalysis_partial_fills_missing_with_false():
    p = _proj(hasAnalysis={"fmea": True, "hara": True})  # others absent
    out = format_project(p, str(ObjectId()))
    ha = out["hasAnalysis"]
    assert ha["fmea"] is True
    assert ha["hara"] is True
    assert ha["fmeda"] is False
    assert ha["fta"] is False
    assert ha["sotif"] is False


def test_project_description_defaults_to_empty_string():
    p = _proj()
    p.pop("description", None)
    out = format_project(p, str(ObjectId()))
    assert out["description"] == ""


# ── format_project: datetime serialization ─────────────────────────────────────

def test_project_datetimes_isoformatted():
    from datetime import datetime
    created = datetime(2025, 1, 1, 12, 0, 0)
    updated = datetime(2025, 6, 1, 8, 30, 0)
    p = _proj(createdAt=created, updatedAt=updated)
    out = format_project(p, str(ObjectId()))
    assert out["createdAt"] == created.isoformat()
    assert out["updatedAt"] == updated.isoformat()


def test_project_missing_timestamps_default_to_now_isoformat():
    # createdAt/updatedAt absent → `project.get(..., datetime.utcnow())` supplies
    # a fresh datetime → .isoformat() string. Assert it's a parseable ISO string,
    # not the exact value (it's "now").
    from datetime import datetime
    p = _proj()  # no createdAt/updatedAt
    out = format_project(p, str(ObjectId()))
    # Round-trips through fromisoformat without error.
    datetime.fromisoformat(out["createdAt"])
    datetime.fromisoformat(out["updatedAt"])