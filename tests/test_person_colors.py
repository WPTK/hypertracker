"""Everyone on the board keeps one colour: assigned once, reused only when all are taken."""

import pytest
from fastapi.testclient import TestClient
from helpers import day, seed_airports

from app import config, db, lifecycle
from app.main import app


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    db.init_db()
    with db.get_conn() as c:
        yield c


def post(conn, owner):
    conn.execute(
        "INSERT INTO trips (owner_id, owner_name, created_at, ends_at) VALUES (?,?,?,?)",
        (owner, owner, 1, 9_999_999_999),
    )
    db.assign_color(conn, owner)


def color(conn, owner):
    return conn.execute("SELECT color FROM person_colors WHERE owner_id = ?", (owner,)).fetchone()["color"]


def test_colors_are_handed_out_in_order_then_shared(conn):
    people = [f"p{i}" for i in range(db.PERSON_COLORS + 2)]
    for p in people:
        post(conn, p)
    assert [color(conn, p) for p in people] == [*range(db.PERSON_COLORS), 0, 1]


def test_a_person_keeps_their_color(conn):
    post(conn, "a")
    post(conn, "b")
    conn.execute("DELETE FROM trips WHERE owner_id = 'b'")
    post(conn, "c")  # b has nothing on the board, so c may use the same colour
    post(conn, "b")
    assert (color(conn, "a"), color(conn, "b"), color(conn, "c")) == (0, 1, 1)


def test_board_payload_carries_the_color(conn):
    post(conn, "a")
    post(conn, "b")
    conn.commit()
    assert {t["owner_name"]: t["color"] for t in lifecycle.active_trips_sync()} == {"a": 0, "b": 1}


def test_posting_a_trip_gives_the_person_a_color(tmp_path, monkeypatch):
    """Through the real API: the tests above call assign_color themselves."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setattr(config, "OPEN_BOARD", True)
    with TestClient(app) as client:
        seed_airports()
        for name in ("Ana", "Ben"):
            body = {"name": name, "out": [{"from": "JAX", "to": "DEN", "date": day(5)}], "ret": []}
            assert client.post("/api/trips", json=body).status_code == 200
        got = {t["owner_name"]: t["color"] for t in client.get("/api/trips").json()["trips"]}
    assert got == {"Ana": 0, "Ben": 1}
