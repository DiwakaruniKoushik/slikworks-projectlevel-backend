# tests/unit/test_webhook_payloads.py

"""
No-DB tier: the 9 webhook builders in app.api.v1.webhooks, driven through the
unauthenticated HTTP endpoints (client_no_db — no Docker) with the broadcast
recorder asserting ROUTE-COMPUTED payloads.

The builders are NOT uniform. Four distinct forwarding rules, each pinned:
  fmea   : flattens metadata, but `key not in broadcast_data` guards the 4
           reserved keys AND drops None values.
  hazop  : forwards an optional list with `if value is not None
           or field == "changeType"` → changeType included EVEN IF null;
           all other optionals only when present.
  hara / scenario / verification-review : plain `if value is not None` →
           null optionals dropped, no changeType exception.
  fmeda-templates : broadcast_to_ALL (global), not broadcast_to_project —
           EXCEPT the real ConnectionManager has no broadcast_to_all (bug #3).

Auth posture: every endpoint here is unauthenticated (no token, no shared
secret). One test documents that as current behavior; it flips cleanly to a
security spec if a shared-secret guard is later added (posture ruling pending).

BUG #3: /fmeda-templates-updated calls manager.broadcast_to_all(), which does
not exist on ConnectionManager → AttributeError → 500 in production; the endpoint
has never worked. Covered by TWO tests below:
  - test_fmeda_templates_calls_broadcast_to_all_via_recorder (uses `broadcasts`,
    so the recorder supplies the method): asserts the INTENDED wiring, passes.
  - test_fmeda_templates_real_manager_500s (NO `broadcasts`, real manager):
    xfail(strict) asserting the endpoint SHOULD return 200; today it 500s.
"""

import pytest

BASE = "/api/v1/webhooks"

RESERVED_FMEA = {"projectId", "updatedBy", "updateType", "fmeaId"}


# ── fmea-updated: metadata flatten + clobber guard + None drop ─────────────────

async def test_fmea_flattens_metadata_into_top_level(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/fmea-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "form_sheet",
        "fmeaId": "f1",
        "metadata": {"changeType": "regen", "componentId": "c9"},
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fmea:updated")
    # Reserved keys present…
    assert data["projectId"] == "p1"
    assert data["updateType"] == "form_sheet"
    assert data["fmeaId"] == "f1"
    # …and metadata flattened alongside them.
    assert data["changeType"] == "regen"
    assert data["componentId"] == "c9"


async def test_fmea_metadata_cannot_clobber_reserved_keys(client_no_db, broadcasts):
    # metadata tries to overwrite reserved keys — the `key not in broadcast_data`
    # guard must reject all four.
    r = await client_no_db.post(f"{BASE}/fmea-updated", json={
        "projectId": "real-project",
        "updatedBy": "real@x.test",
        "updateType": "effects",
        "fmeaId": "real-fmea",
        "metadata": {
            "projectId": "HIJACK",
            "updatedBy": "HIJACK",
            "updateType": "HIJACK",
            "fmeaId": "HIJACK",
            "extra": "kept",
        },
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fmea:updated")
    assert data["projectId"] == "real-project"
    assert data["updatedBy"] == "real@x.test"
    assert data["updateType"] == "effects"
    assert data["fmeaId"] == "real-fmea"
    # Non-reserved metadata still passes through.
    assert data["extra"] == "kept"


async def test_fmea_metadata_none_values_dropped(client_no_db, broadcasts):
    # `if value is not None` inside the flatten loop → None-valued metadata keys
    # are NOT added.
    r = await client_no_db.post(f"{BASE}/fmea-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "general",
        "metadata": {"present": "yes", "absent": None},
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fmea:updated")
    assert data["present"] == "yes"
    assert "absent" not in data
    # fmeaId omitted from request → Optional default None still carried (reserved
    # key, always set by the builder regardless of value).
    assert data["fmeaId"] is None


async def test_fmea_no_metadata_is_fine(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/fmea-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test", "updateType": "general",
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fmea:updated")
    assert set(RESERVED_FMEA) <= set(data.keys())


async def test_fmea_new_partial_update_type_accepted(client_no_db, broadcasts):
    # form_sheet_partial was added to the Literal — must validate, not 422.
    r = await client_no_db.post(f"{BASE}/fmea-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test",
        "updateType": "form_sheet_partial",
    })
    assert r.status_code == 200
    assert broadcasts.data_of("fmea:updated")["updateType"] == "form_sheet_partial"


# ── hazop-updated: the changeType-even-if-null quirk ───────────────────────────

async def test_hazop_forwards_present_optional_fields(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/hazop-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "worksheet",
        "hazopId": "h1",
        "changeType": "hazard_id_rename",
        "oldHazardId": "H-1",
        "newHazardId": "H-2",
        "affectedMappings": ["m1", "m2"],
    })
    assert r.status_code == 200
    data = broadcasts.data_of("hazop:updated")
    # The two fields the handoff flagged as previously-dropped.
    assert data["oldHazardId"] == "H-1"
    assert data["newHazardId"] == "H-2"
    assert data["changeType"] == "hazard_id_rename"
    assert data["affectedMappings"] == ["m1", "m2"]


async def test_hazop_changeType_included_even_when_null(client_no_db, broadcasts):
    # THE quirk: `if value is not None or field == "changeType"`. changeType is
    # omitted from the request (defaults None) but must STILL appear in the
    # payload as null — the deliberate "no changeType" signal.
    r = await client_no_db.post(f"{BASE}/hazop-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "architecture",
        # no changeType, no other optionals
    })
    assert r.status_code == 200
    data = broadcasts.data_of("hazop:updated")
    assert "changeType" in data
    assert data["changeType"] is None
    # Every OTHER optional (null) is dropped — only changeType gets the exception.
    for f in ("oldHazardId", "newHazardId", "hazardId", "functionId",
              "functionIds", "affectedMappings", "emptyMappings", "affectedCombos"):
        assert f not in data


async def test_hazop_invalid_update_type_rejected(client_no_db, broadcasts):
    # updateType is a strict Literal — an unknown value is a 422, no broadcast.
    r = await client_no_db.post(f"{BASE}/hazop-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test", "updateType": "not_a_type",
    })
    assert r.status_code == 422
    assert broadcasts.of_type("hazop:updated") == []


# ── hara / scenario / verification-review: plain None-drop rule ────────────────

async def test_hara_drops_null_optionals(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/hara-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "risk_assessment",
        "haraId": "hr1",
        "scenarioId": "s1",
        # changeType, count, hazardId, sourceHazopStudyId, bannerType all omitted
    })
    assert r.status_code == 200
    data = broadcasts.data_of("hara:updated")
    assert data["scenarioId"] == "s1"
    # No changeType exception here (unlike hazop) — null optionals absent.
    assert "changeType" not in data
    assert "count" not in data
    assert "bannerType" not in data


async def test_hara_forwards_count_zero_is_present(client_no_db, broadcasts):
    # Guard is `is not None`, so count=0 (falsy but not None) must be forwarded.
    r = await client_no_db.post(f"{BASE}/hara-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test",
        "updateType": "mapping", "count": 0,
    })
    assert r.status_code == 200
    data = broadcasts.data_of("hara:updated")
    assert data["count"] == 0


async def test_scenario_forwards_present_optionals_only(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/scenario-updated", json={
        "projectId": "p1",
        "updatedBy": "u@x.test",
        "updateType": "comment_added",
        "commentId": "c1",
        # batchId, scenarioId omitted
    })
    assert r.status_code == 200
    data = broadcasts.data_of("scenario:updated")
    assert data["commentId"] == "c1"
    assert "batchId" not in data
    assert "scenarioId" not in data


async def test_verification_review_forwards_present_optionals(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/verification-review-updated", json={
        "projectId": "p1",
        "reviewId": "rev1",
        "updatedBy": "u@x.test",
        "updateType": "override_applied",
        "rowKey": "row-9",
        "verdict": "pass",
        # questionId, criterionId, job* omitted
    })
    assert r.status_code == 200
    data = broadcasts.data_of("verification_review:updated")
    assert data["reviewId"] == "rev1"        # reserved (always present)
    assert data["rowKey"] == "row-9"
    assert data["verdict"] == "pass"
    assert "questionId" not in data
    assert "jobId" not in data


async def test_verification_review_requires_review_id(client_no_db, broadcasts):
    # reviewId is required (not Optional) → omitting it is a 422, no broadcast.
    r = await client_no_db.post(f"{BASE}/verification-review-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test", "updateType": "started",
    })
    assert r.status_code == 422
    assert broadcasts.of_type("verification_review:updated") == []


# ── simple pass-through builders (stpa, fmeda, fta) ────────────────────────────

async def test_stpa_passthrough(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/stpa-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test",
        "updateType": "uca", "analysisId": "a1",
    })
    assert r.status_code == 200
    data = broadcasts.data_of("stpa:updated")
    assert data == {
        "projectId": "p1", "updatedBy": "u@x.test",
        "updateType": "uca", "analysisId": "a1",
    }


async def test_fmeda_passthrough(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/fmeda-updated", json={
        "projectId": "p1", "fmedaId": "fd1", "updatedBy": "u@x.test",
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fmeda:updated")
    assert data == {"projectId": "p1", "fmedaId": "fd1", "updatedBy": "u@x.test"}


async def test_fta_passthrough(client_no_db, broadcasts):
    r = await client_no_db.post(f"{BASE}/fta-updated", json={
        "projectId": "p1", "updatedBy": "u@x.test",
        "updateType": "tree", "analysisId": "a1",
    })
    assert r.status_code == 200
    data = broadcasts.data_of("fta:updated")
    assert data["updateType"] == "tree"


# ── fmeda-templates: intended wiring (recorder) + bug #3 real-manager 500 ──────

async def test_fmeda_templates_calls_broadcast_to_all_via_recorder(client_no_db, broadcasts):
    # THROUGH the recorder: passes today because the recorder supplies
    # broadcast_to_all. Documents the INTENDED wiring — a global broadcast with
    # no project scope — NOT whether the real manager supports it. (It does not;
    # see the companion test below.)
    r = await client_no_db.post(f"{BASE}/fmeda-templates-updated", json={})
    assert r.status_code == 200
    hits = broadcasts.of_type("fmeda:templates_updated")
    assert len(hits) == 1
    assert hits[0]["method"] == "broadcast_to_all"
    assert hits[0]["project_id"] is None
    assert hits[0]["message"]["data"] == {}


@pytest.mark.xfail(
    strict=True,
    reason="BUG #3: ConnectionManager has no broadcast_to_all, but "
           "/fmeda-templates-updated calls it → AttributeError → 500 in "
           "production. The endpoint has never worked. Fix: add broadcast_to_all "
           "to ConnectionManager (iterate connection_info, send to every socket, "
           "clean up failures like broadcast_to_project). Then delete this marker.",
)
async def test_fmeda_templates_real_manager_500s(client_no_db):
    # NO `broadcasts` fixture → the REAL, unpatched ConnectionManager is used, so
    # the missing method actually bites. Asserts the CORRECT outcome (200); today
    # it 500s. MUST stay recorder-free — if `broadcasts` is ever added to this
    # signature the recorder masks the bug and this becomes a false pass.
    r = await client_no_db.post(f"{BASE}/fmeda-templates-updated", json={})
    assert r.status_code == 200


# ── auth posture (characterization — flips if a shared secret is added) ────────

async def test_webhooks_currently_require_no_auth(client_no_db, broadcasts):
    # DOCUMENTS current posture: no Authorization header, still 200 + broadcast.
    # If a shared-secret guard is later added, this test's expectation changes
    # (→ 401/403 without the secret) and it becomes a security spec.
    r = await client_no_db.post(f"{BASE}/stpa-updated", json={
        "projectId": "p1", "updatedBy": "anon", "updateType": "general",
    })
    assert r.status_code == 200
    assert broadcasts.of_type("stpa:updated")