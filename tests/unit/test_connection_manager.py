# tests/test_connection_manager.py

"""
Unit tests for ConnectionManager (app.api.v1.websocket). No Docker, no app,
no real sockets — a FakeWebSocket records sends and can be told to fail.

This is the direct-unit half of the WebSocket strategy; the /ws/{project_id}
auth+access flow is integration-tested separately (file 15) because httpx's
ASGITransport can't drive real WebSocket connections.

Covered:
  connect       room creation, membership, connection_info, idempotent-ish re-add
  disconnect    room removal, EMPTY-ROOM deletion, connection_info cleanup,
                unknown-socket no-op
  broadcast_to_project   delivery to all, `exclude`, empty/unknown room warn-return,
                         failed-send cleanup (iterates a .copy(), so mid-loop
                         disconnect is safe)
  send_to_user  case/space-insensitive email match, multi-connection fan-out,
                non-matching skip, FAILED-SEND deferred cleanup (locks the
                two-phase delete that keeps live-dict iteration safe)
  send_to_connection   success + failure-triggers-disconnect
"""

import pytest

from app.api.v1.websocket import ConnectionManager


class FakeWebSocket:
    """
    Stand-in for a Starlette WebSocket. Records accept() and every send_text().
    If `fail=True`, send_text raises to exercise failed-connection cleanup.
    Hashable by identity (default object identity) so it works in sets/dicts.
    """
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.accepted = False
        self.sent: list[str] = []

    async def accept(self):
        self.accepted = True

    async def send_text(self, text: str):
        if self.fail:
            raise RuntimeError("simulated send failure")
        self.sent.append(text)


@pytest.fixture
def mgr():
    # Fresh manager per test — the production module-level singleton is never
    # touched here; these tests construct their own instances.
    return ConnectionManager()


# ── connect ────────────────────────────────────────────────────────────────────

async def test_connect_accepts_and_registers(mgr):
    ws = FakeWebSocket()
    await mgr.connect(ws, "proj-1", "u@x.test", "uid-1")

    assert ws.accepted is True
    assert ws in mgr.project_rooms["proj-1"]
    info = mgr.connection_info[ws]
    assert info == {"project_id": "proj-1", "user_email": "u@x.test", "user_id": "uid-1"}


async def test_connect_multiple_sockets_same_room(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    await mgr.connect(b, "proj-1", "b@x.test", "uid-b")
    assert mgr.project_rooms["proj-1"] == {a, b}


async def test_connect_separate_rooms_are_isolated(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    await mgr.connect(b, "proj-2", "b@x.test", "uid-b")
    assert mgr.project_rooms["proj-1"] == {a}
    assert mgr.project_rooms["proj-2"] == {b}


# ── disconnect ──────────────────────────────────────────────────────────────────

async def test_disconnect_removes_socket_and_info(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    await mgr.connect(b, "proj-1", "b@x.test", "uid-b")

    mgr.disconnect(a)
    assert a not in mgr.connection_info
    assert a not in mgr.project_rooms["proj-1"]
    # b untouched, room survives (still has b).
    assert b in mgr.project_rooms["proj-1"]


async def test_disconnect_last_socket_deletes_empty_room(mgr):
    a = FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    mgr.disconnect(a)
    # Empty room is deleted entirely, not left as an empty set.
    assert "proj-1" not in mgr.project_rooms
    assert a not in mgr.connection_info


async def test_disconnect_unknown_socket_is_noop(mgr):
    ghost = FakeWebSocket()
    # Not connected — early `if websocket not in self.connection_info: return`.
    mgr.disconnect(ghost)  # must not raise
    assert mgr.project_rooms == {}


# ── broadcast_to_project ────────────────────────────────────────────────────────

async def test_broadcast_delivers_to_all_in_room(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    await mgr.connect(b, "proj-1", "b@x.test", "uid-b")

    await mgr.broadcast_to_project("proj-1", {"type": "x", "data": {"n": 1}})

    assert len(a.sent) == 1 and len(b.sent) == 1
    # Payload is JSON-serialized once and sent verbatim to each.
    assert a.sent[0] == b.sent[0]
    assert '"type": "x"' in a.sent[0]


async def test_broadcast_respects_exclude(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "a@x.test", "uid-a")
    await mgr.connect(b, "proj-1", "b@x.test", "uid-b")

    await mgr.broadcast_to_project("proj-1", {"type": "x", "data": {}}, exclude=a)

    assert a.sent == []          # excluded
    assert len(b.sent) == 1      # delivered


async def test_broadcast_unknown_room_is_noop(mgr):
    # No room → warning + early return, no raise.
    await mgr.broadcast_to_project("nope", {"type": "x", "data": {}})
    # Nothing to assert beyond "did not raise"; room still absent.
    assert "nope" not in mgr.project_rooms


async def test_broadcast_cleans_up_failed_connections(mgr):
    good, bad = FakeWebSocket(), FakeWebSocket(fail=True)
    await mgr.connect(good, "proj-1", "g@x.test", "uid-g")
    await mgr.connect(bad, "proj-1", "b@x.test", "uid-b")

    await mgr.broadcast_to_project("proj-1", {"type": "x", "data": {}})

    # good got the message; bad failed and was disconnected.
    assert len(good.sent) == 1
    assert bad not in mgr.connection_info
    assert bad not in mgr.project_rooms["proj-1"]
    assert good in mgr.project_rooms["proj-1"]


async def test_broadcast_all_failed_removes_room(mgr):
    bad = FakeWebSocket(fail=True)
    await mgr.connect(bad, "proj-1", "b@x.test", "uid-b")
    await mgr.broadcast_to_project("proj-1", {"type": "x", "data": {}})
    # Sole connection failed → disconnect → empty room deleted.
    assert "proj-1" not in mgr.project_rooms


# ── send_to_user ────────────────────────────────────────────────────────────────

async def test_send_to_user_matches_case_and_whitespace_insensitive(mgr):
    ws = FakeWebSocket()
    await mgr.connect(ws, "proj-1", "User@X.test", "uid-1")
    # Stored email has caps; target has different case + surrounding spaces.
    await mgr.send_to_user("  user@x.TEST ", {"type": "y", "data": {}})
    assert len(ws.sent) == 1


async def test_send_to_user_fans_out_across_connections(mgr):
    # Same user, two sockets (two tabs) in different rooms — both get the message.
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "u@x.test", "uid-1")
    await mgr.connect(b, "proj-2", "u@x.test", "uid-1")
    await mgr.send_to_user("u@x.test", {"type": "y", "data": {}})
    assert len(a.sent) == 1 and len(b.sent) == 1


async def test_send_to_user_skips_non_matching_email(mgr):
    a, b = FakeWebSocket(), FakeWebSocket()
    await mgr.connect(a, "proj-1", "match@x.test", "uid-a")
    await mgr.connect(b, "proj-1", "other@x.test", "uid-b")
    await mgr.send_to_user("match@x.test", {"type": "y", "data": {}})
    assert len(a.sent) == 1
    assert b.sent == []


async def test_send_to_user_failed_send_is_cleaned_up_after_loop(mgr):
    # LOCKS the two-phase delete. send_to_user iterates connection_info LIVE
    # (not a copy), then disconnects failures in a SEPARATE loop. If a refactor
    # deletes inline, this raises "dict changed size during iteration".
    bad = FakeWebSocket(fail=True)
    good = FakeWebSocket()
    await mgr.connect(bad, "proj-1", "dup@x.test", "uid-bad")
    await mgr.connect(good, "proj-2", "dup@x.test", "uid-good")

    await mgr.send_to_user("dup@x.test", {"type": "y", "data": {}})  # must not raise

    assert bad not in mgr.connection_info      # failed one cleaned up
    assert len(good.sent) == 1                 # healthy one still delivered
    assert good in mgr.connection_info


# ── send_to_connection ──────────────────────────────────────────────────────────

async def test_send_to_connection_delivers(mgr):
    ws = FakeWebSocket()
    await mgr.connect(ws, "proj-1", "u@x.test", "uid-1")
    await mgr.send_to_connection(ws, {"type": "connection:success", "data": {}})
    assert len(ws.sent) == 1
    assert "connection:success" in ws.sent[0]


async def test_send_to_connection_failure_triggers_disconnect(mgr):
    bad = FakeWebSocket(fail=True)
    await mgr.connect(bad, "proj-1", "b@x.test", "uid-b")
    await mgr.send_to_connection(bad, {"type": "x", "data": {}})
    # Failed send → disconnect → removed from info + empty room deleted.
    assert bad not in mgr.connection_info
    assert "proj-1" not in mgr.project_rooms