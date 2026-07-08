# tests/conftest.py

"""
Shared fixtures for the collaboration (project-level) backend test suite.

Two load-bearing decisions (see handoff notes):

1. app.db.database is a MODULE GLOBAL, not a FastAPI dependency. Routes call
   get_database() directly, which reads that global at call time. So we inject
   the test DB by monkeypatching `app.db.database` — NOT via
   dependency_overrides[get_database] (which would only cover users.py). This
   one seam covers every module, including websocket.py.

2. Only verify_supabase_token is overridden (identity injection). require_admin
   and get_mongo_user_id run FOR REAL:
     - admin gating flows through settings.ADMIN_EMAILS (see admin_env)
     - owner-id resolution runs the real find/link/create logic against the DB
   This keeps the auth-tier tests honest.

Motor clients are created PER TEST so they bind to the current event loop —
sharing a session-scoped motor client across function-scoped loops is the
classic "event loop is closed" failure with pytest-asyncio.

Tiering:
  - `client`        DB-backed route tests  → pulls the Mongo container (Docker)
  - `client_no_db`  webhook-tier tests     → no DB, no Docker. Does NOT patch
                    broadcasts; a test that wants the recorder pulls `broadcasts`
                    explicitly. This lets the bug #3 red spec hit the REAL,
                    unpatched ConnectionManager (which has no broadcast_to_all).
  - WebSocket integration uses its own sync-TestClient plumbing (test file 15),
    because httpx's ASGITransport cannot drive WebSocket connections.
"""

import warnings
from datetime import datetime

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient
from motor.motor_asyncio import AsyncIOMotorClient

# Silence the noisy datetime.utcnow() deprecation the app emits under 3.12 —
# it's the app's own call, not ours to fix in the test harness.
warnings.filterwarnings("ignore", category=DeprecationWarning)

from testcontainers.mongodb import MongoDbContainer  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from app.main import app  # noqa: E402
from app.config import settings  # noqa: E402
from app.middleware.auth import SupabaseUser, verify_supabase_token  # noqa: E402


# ── Identity constants ────────────────────────────────────────────────────────
# The default owner is seeded by the `client` fixture; its supabaseId matches
# the injected SupabaseUser.id so get_mongo_user_id resolves it deterministically.
OWNER_EMAIL = "owner@slik.dev"
OWNER_SUPABASE_ID = "sb-owner-0001"

ADMIN_EMAIL = "admin@slik.dev"
ADMIN_SUPABASE_ID = "sb-admin-0001"


def make_identity(email: str, supabase_id: str, token: str = "tok-test") -> SupabaseUser:
    """Build a SupabaseUser exactly as verify_supabase_token would return."""
    return SupabaseUser(user_id=supabase_id, email=email, token=token)


# ── Broadcast recorder ────────────────────────────────────────────────────────
# Analog of HAZOP's webhook recorder: patch the singleton ConnectionManager's
# broadcast methods to capture (method, target, message) so tests can assert the
# ROUTE-COMPUTED payload — e.g. that hazop-updated forwards oldHazardId/newHazardId,
# that fmea-updated flattens metadata without clobbering reserved keys, that
# member/project mutations emit the right event type and data.
#
# NOTE: broadcast_to_all is NOT a real method on the deployed ConnectionManager
# (websocket.py) even though webhooks.py calls it — that's bug #3. The recorder
# provides it anyway (so payload-shape tests can run), and the patch uses
# raising=False so monkeypatch doesn't choke on the missing attribute. The
# missing-method bug itself is captured as a recorder-free red spec in
# test_webhook_payloads.py.

class BroadcastRecorder:
    def __init__(self):
        self.calls: list[dict] = []

    async def broadcast_to_project(self, project_id, message, exclude=None):
        self.calls.append({
            "method": "broadcast_to_project",
            "project_id": project_id,
            "message": message,
        })

    async def broadcast_to_all(self, message):
        self.calls.append({
            "method": "broadcast_to_all",
            "project_id": None,
            "message": message,
        })

    async def send_to_user(self, email, message):
        self.calls.append({
            "method": "send_to_user",
            "email": email,
            "message": message,
        })

    # ── query helpers ──
    @property
    def types(self) -> list[str]:
        return [c["message"].get("type") for c in self.calls]

    @property
    def last(self) -> dict | None:
        return self.calls[-1] if self.calls else None

    def of_type(self, event_type: str) -> list[dict]:
        return [c for c in self.calls if c["message"].get("type") == event_type]

    def data_of(self, event_type: str) -> dict | None:
        """The `data` payload of the first broadcast of the given event type."""
        hits = self.of_type(event_type)
        return hits[0]["message"].get("data") if hits else None

    def for_project(self, project_id: str) -> list[dict]:
        return [c for c in self.calls if c.get("project_id") == project_id]


@pytest.fixture
def broadcasts(monkeypatch):
    """
    Patch the singleton manager's broadcast methods with a recorder.

    raising=False on all three because broadcast_to_all is NOT defined on the
    deployed ConnectionManager (bug #3). Without raising=False, monkeypatch
    raises AttributeError at setup for every test that pulls this fixture.
    """
    from app.api.v1 import websocket as ws_mod
    rec = BroadcastRecorder()
    monkeypatch.setattr(ws_mod.manager, "broadcast_to_project", rec.broadcast_to_project, raising=False)
    monkeypatch.setattr(ws_mod.manager, "broadcast_to_all", rec.broadcast_to_all, raising=False)
    monkeypatch.setattr(ws_mod.manager, "send_to_user", rec.send_to_user, raising=False)
    return rec


# ── Mongo container + per-test DB ─────────────────────────────────────────────

@pytest.fixture(scope="session")
def mongo_container():
    """Session-scoped mongo:7.0 (sync Docker control — no event loop bound)."""
    with MongoDbContainer("mongo:7.0") as container:
        yield container


@pytest.fixture(scope="session")
def mongo_uri(mongo_container) -> str:
    return mongo_container.get_connection_url()


@pytest.fixture
async def test_db(mongo_uri):
    """
    Fresh, isolated database per test. The motor client is created HERE so it
    binds to the current test's event loop; dropped + closed on teardown.
    """
    client = AsyncIOMotorClient(mongo_uri)
    db_name = f"test_{ObjectId()}"
    db = client[db_name]
    try:
        yield db
    finally:
        await client.drop_database(db_name)
        client.close()


# ── Seed factories ────────────────────────────────────────────────────────────

@pytest.fixture
def seed_user(test_db):
    """Insert a users doc; returns its Mongo _id as a str."""
    async def _seed(email: str, supabase_id: str, **extra) -> str:
        now = datetime.utcnow()
        doc = {
            "supabaseId": supabase_id,
            "email": email,
            "createdAt": now,
            "updatedAt": now,
            "privacyPolicyAccepted": False,
            "privacyPolicyAcceptedAt": None,
            **extra,
        }
        res = await test_db.users.insert_one(doc)
        return str(res.inserted_id)
    return _seed


@pytest.fixture
def seed_project(test_db):
    """
    Insert a projects doc faithful to the real shape — note the deliberate
    userId asymmetry the routes depend on:
       top-level userId : ObjectId  (owner query uses ObjectId(mongo_user_id))
       members[].userId : str       (member query uses the raw string id)
    Returns the inserted doc (with _id).
    """
    async def _seed(
        owner_id: str,
        *,
        name: str = "Test Project",
        description: str = "",
        owner_email: str = OWNER_EMAIL,
        members: list | None = None,
        has_analysis: dict | None = None,
    ) -> dict:
        now = datetime.utcnow()
        default_members = [{
            "userId": owner_id,          # STRING — matches members.$elemMatch query
            "email": owner_email,
            "role": "admin",
            "status": "accepted",
            "invitedAt": now,
            "acceptedAt": now,
        }]
        doc = {
            "name": name,
            "description": description,
            "userId": ObjectId(owner_id),  # OBJECTID — matches owner query
            "members": members if members is not None else default_members,
            "createdAt": now,
            "updatedAt": now,
            "hasAnalysis": has_analysis or {
                "fmea": False, "fmeda": False, "fta": False,
                "sotif": False, "hara": False,
            },
        }
        res = await test_db.projects.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc
    return _seed


# ── Authed in-process client ──────────────────────────────────────────────────

class AuthedClient:
    """
    Thin wrapper over httpx.AsyncClient. Delegates .get/.post/.patch/.delete to
    the inner client and exposes identity switches. Mutating auth_state changes
    who verify_supabase_token returns on the NEXT request.
    """
    def __init__(self, http: AsyncClient, auth_state: dict, owner_id: str):
        self._http = http
        self._auth = auth_state
        self.owner_id = owner_id
        self.owner_email = OWNER_EMAIL
        self.owner_supabase_id = OWNER_SUPABASE_ID

    def __getattr__(self, name):
        # Delegates request methods (get/post/patch/delete/request/...) to httpx.
        return getattr(self._http, name)

    def as_user(self, email: str, supabase_id: str) -> "AuthedClient":
        self._auth["user"] = make_identity(email, supabase_id)
        return self

    def as_owner(self) -> "AuthedClient":
        self._auth["user"] = make_identity(OWNER_EMAIL, OWNER_SUPABASE_ID)
        return self

    def as_admin(self) -> "AuthedClient":
        # Requires the admin_env fixture to also be active, else require_admin 403s.
        self._auth["user"] = make_identity(ADMIN_EMAIL, ADMIN_SUPABASE_ID)
        return self

    def as_anon(self) -> "AuthedClient":
        # Makes verify_supabase_token raise 401, simulating a missing/invalid token.
        self._auth["user"] = None
        return self


@pytest.fixture
async def client(test_db, broadcasts, monkeypatch):
    """
    DB-backed in-process client. Wires:
      - app.db.database  → test_db (the one seam that covers all modules)
      - verify_supabase_token → injected identity (default: seeded owner)
      - broadcast recorder active (via `broadcasts` dependency)
    Lifespan never runs (httpx ASGITransport doesn't fire it), so
    connect_to_mongo() is never called — the monkeypatched global is the DB.
    """
    monkeypatch.setattr("app.db.database", test_db)

    # Seed the default owner so get_mongo_user_id resolves a stable _id.
    now = datetime.utcnow()
    res = await test_db.users.insert_one({
        "supabaseId": OWNER_SUPABASE_ID,
        "email": OWNER_EMAIL,
        "createdAt": now,
        "updatedAt": now,
        "privacyPolicyAccepted": False,
        "privacyPolicyAcceptedAt": None,
    })
    owner_id = str(res.inserted_id)

    auth_state = {"user": make_identity(OWNER_EMAIL, OWNER_SUPABASE_ID)}

    async def _override_verify() -> SupabaseUser:
        u = auth_state["user"]
        if u is None:
            raise HTTPException(status_code=401, detail="No auth (test as_anon)")
        return u

    app.dependency_overrides[verify_supabase_token] = _override_verify
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield AuthedClient(http, auth_state, owner_id)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
async def client_no_db():
    """
    No-DB client for the webhook tier. Webhook endpoints are unauthenticated and
    never call get_database — they only invoke the broadcast methods. No
    container, no Docker.

    Does NOT patch broadcasts. A webhook test that wants to assert payloads pulls
    the `broadcasts` fixture explicitly in its own signature (alongside this one).
    A test that omits `broadcasts` therefore exercises the REAL, unpatched
    ConnectionManager — which is exactly what the bug #3 red spec needs (the real
    manager has no broadcast_to_all → the fmeda-templates endpoint 500s).
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


# ── Admin gating ──────────────────────────────────────────────────────────────

@pytest.fixture
def admin_env(monkeypatch):
    """
    Populate settings.ADMIN_EMAILS so the REAL require_admin gate passes for the
    admin identity. Use together with `client.as_admin()`:

        async def test_x(client, admin_env):
            client.as_admin()
            ...
    """
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ADMIN_EMAIL)
    return ADMIN_EMAIL