"""What the API may claim about a flight when the last answer about it is old or odd."""

import datetime as dt

import pytest

from app import airplaneslive, flightstatus, lifecycle
from app.main import _LEG_COLS

DEP = dt.datetime(2026, 10, 3, 12, 0, tzinfo=dt.UTC)


@pytest.fixture
def shaped(monkeypatch):
    """shape_trip for one flight (12:00 to 16:00) at a given hour after departure."""

    def at(hours, state=None, live=None):
        monkeypatch.setattr(lifecycle, "now", lambda: int((DEP + dt.timedelta(hours=hours)).timestamp()))
        monkeypatch.setattr(flightstatus, "get", lambda _leg: {"state": state} if state else None)
        monkeypatch.setattr(airplaneslive, "get_state", lambda _callsign: live)
        leg = dict.fromkeys(_LEG_COLS)
        leg |= {"direction": "out", "seq": 0, "flight_no": "UA1", "callsign": "UAL1"}
        leg |= {"dep_utc": "2026-10-03 12:00Z", "arr_utc": "2026-10-03 16:00Z"}
        trip = lifecycle.shape_trip({"id": 1, "owner_id": "a", "owner_name": "Ana"}, [leg])
        return trip["out"][0]["live_state"], trip["out"][0]["flight_status"]

    return at


def test_en_route_counts_while_the_flight_can_be_up(shaped):
    assert shaped(1, state="airborne") == ("airborne", "airborne")


def test_a_flight_nobody_reported_down_does_not_stay_up_for_days(shaped):
    assert shaped(5, state="airborne") == (None, None)
    assert shaped(72, state="airborne") == (None, None)


def test_a_plane_seen_on_the_ground_beats_an_old_en_route(shaped):
    assert shaped(1, state="airborne", live="on_ground") == ("on_ground", None)


def test_a_cancelled_flight_is_never_in_the_air(shaped):
    assert shaped(1, state="cancelled", live="airborne") == (None, "cancelled")


def test_landed_and_delayed_pass_through(shaped):
    assert shaped(72, state="landed") == (None, "landed")
    assert shaped(-1, state="delayed") == (None, "delayed")
