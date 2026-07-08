# tests/integration/test_websocket_endpoint.py

"""
WebSocket endpoint tests for app.api.v1.websocket (Docker + sync TestClient).

This file is DELIBERATELY DIFFERENT from every other integration file:

  - httpx ASGITransport cannot drive websockets → we use Starlette's SYNC
    TestClient.websocket_connect, NOT the async `client` fixture.
  - TestClient runs the app LIFESPAN (real connect_to_mongo). The FIRST attempt
    to no-op the lifespan FAILED: main.py does `from app.db import
    connect_to_mongo`, binding the name at import, so monkeypatching
    `app.db.connect_to_mongo` never touched the reference the lifespan closure
    holds. (First run proved it — logs showed the real mongodb://localhost:27017
    / fmea_db connection, and every seeded project was "not found".)
  - FIX (this version): DON'T fight the lifespan. Point settings.MONGODB_URI and
    settings.MONGODB_DATABASE at the testcontainer + a fresh db name BEFORE
    TestClient starts. The real connect_to_mongo then connects to exactly the DB
    we seed. Seeding + teardown use SYNC pymongo (no event loop, no cross-loop
    motor issues at all).
  - verify_websocket_token makes its OWN httpx GET /auth/v1/user (not the shared
    dep, not overridable) → respx mocks it, same as the auth-tier unit file.

Coverage: token-verify failure (1011), invalid project id / not found / access
denied (all 1003), owner + accepted-member accept + connection:success,
ping→pong, pending-member denial.
"""

import pytest
import respx
from bson import ObjectId
from httpx import Response
from pymongo import MongoClient
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from app.main import app

pytestmark = [pytest.mark.integration, pytest.mark.security]

FAKE_SUPABASE_URL = "https://fake.supabase.test"
USER_ENDPOINT = f"{FAKE_SUPABASE_URL}/auth/v1/user"


# ── env: point the app at the container DB + seed with SYNC pymongo ───────────

@pytest.fixture
def ws_env(mongo_uri, monkeypatch):
    """
    Prepare a TestClient-compatible environment WITHOUT fighting the lifespan:

      - Point settings.MONGODB_URI/MONGODB_DATABASE at the testcontainer and a
        fresh per-test db name. The REAL connect_to_mongo (run by TestClient's
        lifespan) then connects to exactly this DB and sets app.db.database to it.
      - Point verify_websocket_token at a respx-mockable Supabase host.
      - Expose a SYNC seeding helper (pymongo) — no event loop, no motor, so none
        of the cross-loop fragility that killed the first attempt.

    Returns a handle with .seed(dict_of_collections) and the db name.
    """
    monkeypatch.setattr(settings, "SUPABASE_URL", FAKE_SUPABASE_URL)
    monkeypatch.setattr(settings, "SUPABASE_ANON_KEY", "anon-test")

    db_name = f"test_ws_{ObjectId()}"
    monkeypatch.setattr(settings, "MONGODB_URI", mongo_uri)
    monkeypatch.setattr(settings, "MONGODB_DATABASE", db_name)

    sync_client = MongoClient(mongo_uri)

    class Handle:
        def __init__(self, dbn):
            self.db_name = dbn

        def seed(self, collections: dict):
            """collections: {collection_name: [docs...]}. Sync insert via pymongo."""
            db = sync_client[self.db_name]
            for coll, docs in collections.items():
                if docs:
                    db[coll].insert_many(docs)

    handle = Handle(db_name)
    try:
        yield handle
    finally:
        sync_client.drop_database(db_name)
        sync_client.close()


def _mock_supabase_ok(respx_router, *, user_id, email):
    respx_router.get(USER_ENDPOINT).mock(
        return_value=Response(200, json={"id": user_id, "email": email})
    )


def _ws_url(project_id, token="tok"):
    return f"/api/v1/projects/ws/{project_id}?token={token}"


# ── token verification failure → 1011 ────────────────────────────────────────

def test_ws_token_verification_failure_closes_1011(ws_env):
    # verify_websocket_token raises (Supabase 401) → outer except → close 1011.
    with respx.mock:
        respx.get(USER_ENDPOINT).mock(return_value=Response(401, json={}))
        with TestClient(app) as tc:
            with pytest.raises(WebSocketDisconnect) as exc:
                with tc.websocket_connect(_ws_url(str(ObjectId()))):
                    pass
    assert exc.value.code == 1011


# ── invalid project id → 1003 ─────────────────────────────────────────────────

def test_ws_invalid_project_id_closes_1003(ws_env):
    with respx.mock:
        _mock_supabase_ok(respx, user_id="sb-1", email="u@x.dev")
        with TestClient(app) as tc:
            with pytest.raises(WebSocketDisconnect) as exc:
                with tc.websocket_connect(_ws_url("not-an-objectid")):
                    pass
    assert exc.value.code == 1003


# ── project not found → 1003 ──────────────────────────────────────────────────

def test_ws_project_not_found_closes_1003(ws_env):
    with respx.mock:
        _mock_supabase_ok(respx, user_id="sb-1", email="u@x.dev")
        with TestClient(app) as tc:
            with pytest.raises(WebSocketDisconnect) as exc:
                # Valid ObjectId, but no such project (DB is empty this test).
                with tc.websocket_connect(_ws_url(str(ObjectId()))):
                    pass
    assert exc.value.code == 1003


# ── access denied → 1003 ──────────────────────────────────────────────────────

def test_ws_access_denied_closes_1003(ws_env):
    # Project owned by someone else; the connecting user is neither owner nor
    # accepted member → 1003.
    owner_oid = ObjectId()
    project_id = ObjectId()

    ws_env.seed({
        "users": [{"supabaseId": "sb-owner", "email": "owner@x.dev"}],
        "projects": [{
            "_id": project_id,
            "name": "Private",
            "userId": owner_oid,   # different owner
            "members": [{"userId": str(owner_oid), "email": "owner@x.dev",
                         "role": "admin", "status": "accepted"}],
        }],
    })

    with respx.mock:
        # Connecting as an unrelated user.
        _mock_supabase_ok(respx, user_id="sb-stranger", email="stranger@x.dev")
        with TestClient(app) as tc:
            with pytest.raises(WebSocketDisconnect) as exc:
                with tc.websocket_connect(_ws_url(str(project_id))):
                    pass
    assert exc.value.code == 1003


# ── owner accepts → connection:success + ping/pong ────────────────────────────

def test_ws_owner_connects_and_receives_success(ws_env):
    owner_oid = ObjectId()
    project_id = ObjectId()

    # User doc's supabaseId matches the token identity so get_mongo_user_id
    # resolves this _id → equals top-level userId → is_owner True.
    ws_env.seed({
        "users": [{"_id": owner_oid, "supabaseId": "sb-owner", "email": "owner@x.dev"}],
        "projects": [{
            "_id": project_id,
            "name": "Mine",
            "userId": owner_oid,
            "members": [{"userId": str(owner_oid), "email": "owner@x.dev",
                         "role": "admin", "status": "accepted"}],
        }],
    })

    with respx.mock:
        _mock_supabase_ok(respx, user_id="sb-owner", email="owner@x.dev")
        with TestClient(app) as tc:
            with tc.websocket_connect(_ws_url(str(project_id))) as ws:
                first = ws.receive_json()
                assert first["type"] == "connection:success"
                assert first["data"]["project_id"] == str(project_id)

                # ping → pong keepalive, echoing timestamp.
                ws.send_json({"type": "ping", "timestamp": 12345})
                pong = ws.receive_json()
                assert pong["type"] == "pong"
                assert pong["timestamp"] == 12345


# ── accepted member accepts → connection:success ──────────────────────────────

def test_ws_accepted_member_connects(ws_env):
    owner_oid = ObjectId()
    member_oid = ObjectId()
    project_id = ObjectId()

    ws_env.seed({
        "users": [{"_id": member_oid, "supabaseId": "sb-member", "email": "m@x.dev"}],
        "projects": [{
            "_id": project_id,
            "name": "Shared",
            "userId": owner_oid,
            "members": [
                {"userId": str(owner_oid), "email": "owner@x.dev",
                 "role": "admin", "status": "accepted"},
                {"userId": str(member_oid), "email": "m@x.dev",
                 "role": "editor", "status": "accepted"},
            ],
        }],
    })

    with respx.mock:
        _mock_supabase_ok(respx, user_id="sb-member", email="m@x.dev")
        with TestClient(app) as tc:
            with tc.websocket_connect(_ws_url(str(project_id))) as ws:
                assert ws.receive_json()["type"] == "connection:success"


# ── pending member rejected → 1003 ────────────────────────────────────────────

def test_ws_pending_member_denied_1003(ws_env):
    owner_oid = ObjectId()
    member_oid = ObjectId()
    project_id = ObjectId()

    ws_env.seed({
        "users": [{"_id": member_oid, "supabaseId": "sb-pending", "email": "p@x.dev"}],
        "projects": [{
            "_id": project_id,
            "name": "Shared",
            "userId": owner_oid,
            "members": [
                {"userId": str(owner_oid), "email": "owner@x.dev",
                 "role": "admin", "status": "accepted"},
                {"userId": str(member_oid), "email": "p@x.dev",
                 "role": "editor", "status": "pending"},   # NOT accepted
            ],
        }],
    })

    with respx.mock:
        _mock_supabase_ok(respx, user_id="sb-pending", email="p@x.dev")
        with TestClient(app) as tc:
            with pytest.raises(WebSocketDisconnect) as exc:
                with tc.websocket_connect(_ws_url(str(project_id))):
                    pass
    assert exc.value.code == 1003