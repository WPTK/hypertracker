"""trips.js decides order, dates and calendar days for the board. Run the real module in Node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "trips.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
NOW = "2026-12-30T04:00:00Z"


def run(body: str, trips: list, mode="mine", tz="America/New_York"):
    script = (
        f"import * as T from {json.dumps(MODULE.as_uri())};"
        f"const now = Date.parse({json.dumps(NOW)});"
        f"const v = T.buildTrips({json.dumps(trips)}, now, {json.dumps(mode)}, {json.dumps(tz)});"
        f"console.log(JSON.stringify({body}));"
    )
    out = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


def leg(seq, a, b, dep_local, arr_local, dep_utc, arr_utc, **kw):
    return {
        "seq": seq,
        "from": a,
        "to": b,
        "from_city": kw.pop("a_city", a),
        "to_city": kw.pop("b_city", b),
        "date_local": dep_local[:10],
        "dep_local": dep_local,
        "arr_local": arr_local,
        "dep_utc": dep_utc,
        "arr_utc": arr_utc,
        **kw,
    }


OUT = leg(
    0,
    "PER",
    "SFO",
    "2027-01-10 22:30+08:00",
    "2027-01-11 06:30-08:00",
    "2027-01-10 14:30Z",
    "2027-01-11 14:30Z",
)
BACK = leg(
    0,
    "SFO",
    "PER",
    "2027-01-16 23:10-08:00",
    "2027-01-18 09:20+08:00",
    "2027-01-17 07:10Z",
    "2027-01-18 01:20Z",
)


def trip(id, owner, out, ret=(), color=0):
    return {
        "id": id,
        "owner_id": owner,
        "owner_name": owner,
        "color": color,
        "out": list(out),
        "ret": list(ret),
    }


def test_dates_follow_the_clock_in_use():
    t = [trip(1, "macd", [OUT], [BACK])]
    dates = {m: run("v.map((t) => T.spanText(t.first, t.last))", t, m)[0] for m in ("mine", "airport", "utc")}
    assert dates == {"mine": "Jan 10 to 17", "airport": "Jan 10 to 18", "utc": "Jan 10 to 18"}
    assert run("v[0].legs.map((l) => l.day)", t, "airport") == ["2027-01-10", "2027-01-16"]
    assert run("v[0].legs.map((l) => l.day)", t, "mine") == ["2027-01-10", "2027-01-17"]


def test_route_text():
    home_elsewhere = {**BACK, "from": "NZAA", "from_city": "Auckland"}
    to_other = {**BACK, "to_city": "Sydney (Mascot)"}
    trips = [
        trip(1, "a", [OUT], [BACK]),
        trip(2, "a", [OUT], [home_elsewhere]),
        trip(3, "a", [OUT], [to_other]),
    ]
    trips += [trip(4, "a", [OUT]), trip(5, "a", [], [to_other])]
    assert run("Object.fromEntries(v.map((t) => [t.id, T.routeText(t)]))", trips) == {
        "1": "PER to SFO and back",
        "2": "PER to SFO, home from Auckland",
        "3": "PER to SFO",
        "4": "PER to SFO",
        "5": "SFO to Sydney",
    }


def test_order_is_airborne_then_next_to_leave_then_finished():
    done = leg(
        0, "A", "B", "2026-12-29 10:00Z", "2026-12-29 12:00Z", "2026-12-29 10:00Z", "2026-12-29 12:00Z"
    )
    air = leg(
        0,
        "A",
        "B",
        "2026-12-30 03:00Z",
        "2026-12-30 09:00Z",
        "2026-12-30 03:00Z",
        "2026-12-30 09:00Z",
        live_state="airborne",
    )
    trips = [
        trip(1, "done", [done]),
        trip(2, "later", [BACK]),
        trip(3, "soon", [OUT]),
        trip(4, "flying", [air]),
    ]
    assert run("v.map((t) => t.owner)", trips) == ["flying", "soon", "later", "done"]
    up = "((n) => [n.state, n.flights.map((f) => f.trip.owner)])(T.nextUp(v, now))"
    assert run(up, trips) == ["air", ["flying"]]
    assert run(up, trips[:3]) == ["next", ["soon"]]
    assert run(up, [trip(3, "soon", [{**OUT, "flight_status": "cancelled"}]), trips[1]]) == [
        "next",
        ["later"],
    ]
    assert run(up, trips[:1]) == ["next", []]


def test_banner_keeps_a_flight_that_should_be_up_until_it_lands():
    """No live signal yet, or ever: the board must not skip ahead to the flight after it."""
    up = "((n) => [n.state, n.flights.map((f) => f.leg.flight_no)])(T.nextUp(v, now))"
    gone = leg(
        0,
        "A",
        "B",
        "2026-12-30 03:50Z",
        "2026-12-30 07:00Z",
        "2026-12-30 03:50Z",
        "2026-12-30 07:00Z",
        flight_no="UA1",
    )
    then = leg(
        1,
        "B",
        "C",
        "2026-12-30 09:00Z",
        "2026-12-30 11:00Z",
        "2026-12-30 09:00Z",
        "2026-12-30 11:00Z",
        flight_no="UA2",
    )
    assert run(up, [trip(1, "jq", [gone, then])]) == ["due", ["UA1"]]
    assert run(up, [trip(1, "jq", [{**gone, "live_state": "airborne"}, then])]) == ["air", ["UA1"]]
    assert run(up, [trip(1, "jq", [{**gone, "flight_status": "landed"}, then])]) == ["next", ["UA2"]]
    assert run(up, [trip(1, "jq", [{**gone, "flight_status": "cancelled"}, then])]) == ["next", ["UA2"]]
    late = {**gone, "dep_utc_est": "2026-12-30 05:00Z", "arr_utc_est": "2026-12-30 08:10Z"}
    assert run(up, [trip(1, "jq", [late, then])]) == ["next", ["UA1"]]


def test_two_in_the_air_soonest_down_first_counting_delays():
    up = "((n) => [n.state, n.flights.map((f) => f.trip.owner)])(T.nextUp(v, now))"
    fly = {"live_state": "airborne"}
    a = leg(
        0, "A", "B", "2026-12-30 02:00Z", "2026-12-30 06:00Z", "2026-12-30 02:00Z", "2026-12-30 06:00Z", **fly
    )
    b = leg(
        0, "A", "B", "2026-12-30 02:00Z", "2026-12-30 07:00Z", "2026-12-30 02:00Z", "2026-12-30 07:00Z", **fly
    )
    assert run(up, [trip(1, "ana", [a]), trip(2, "ben", [b])]) == ["air", ["ana", "ben"]]
    late = {**a, "arr_utc_est": "2026-12-30 09:00Z"}
    assert run(up, [trip(1, "ana", [late]), trip(2, "ben", [b])]) == ["air", ["ben", "ana"]]
    # an answer that has gone stale does not put anyone in the air
    stale = {**a, "live_state": None, "flight_status": "airborne"}
    assert run(up, [trip(1, "ana", [stale]), trip(2, "ben", [b])]) == ["air", ["ben"]]


def test_friends_on_the_same_flight_are_all_named():
    up = "T.nextUp(v, now).flights.map((f) => f.trip.owner)"
    assert run(up, [trip(1, "ana", [OUT]), trip(2, "ben", [OUT]), trip(3, "cy", [BACK])]) == ["ana", "ben"]


def test_when_text_follows_the_flight_that_matters():
    when = "v.map((t) => T.whenText(t, now))"
    assert run(when, [trip(1, "a", [OUT], [BACK])]) == ["departs in 11d 10h"]
    done = leg(
        0, "A", "B", "2026-12-29 10:00Z", "2026-12-29 12:00Z", "2026-12-29 10:00Z", "2026-12-29 12:00Z"
    )
    assert run(when, [trip(1, "a", [done], [BACK])]) == ["departs in 18d 3h"]
    assert run(when, [trip(1, "a", [done])]) == ["landed 16h ago"]


def test_banner_counts_a_flight_without_a_time():
    up = "T.nextUp(v, now).flights.map((f) => f.leg.flight_no)"
    timed = leg(
        1,
        "IAH",
        "AUS",
        "2027-01-26 16:20-06:00",
        "2027-01-26 17:21-06:00",
        "2027-01-26 22:20Z",
        "2027-01-26 23:21Z",
        flight_no="UA1711",
    )
    untimed = {
        "seq": 0,
        "from": "NZAA",
        "to": "IAH",
        "date_local": "2027-01-26",
        "flight_no": "UA6758",
        "manual": True,
    }
    assert run(up, [trip(1, "jq", [untimed, timed])]) == ["UA6758"]
    # on the day: once the flight after it has gone, this one is history
    today = {**untimed, "date_local": "2026-12-30"}
    gone = {**timed, "dep_utc": "2026-12-30 01:00Z", "arr_utc": "2026-12-30 02:00Z"}
    assert run(up, [trip(1, "jq", [today, gone])]) == []
    assert run(up, [trip(1, "jq", [{**untimed, "date_local": "2026-12-20"}])]) == []


def test_calendar_marks_flights_and_days_away():
    trips = [
        trip(1, "macd", [OUT], [BACK], color=1),
        trip(2, "jq", [{**OUT, "date_local": "2027-01-10"}], color=0),
    ]
    months = run("T.calendarMonths(v)", trips)
    assert [(m["year"], m["month"]) for m in months] == [(2027, 0)]
    weeks = months[0]["weeks"]
    assert [d and d["n"] for d in weeks[0]] == [None] * 5 + [1, 2]  # January 2027 starts on a Friday
    assert all(d["lanes"] == [] for d in weeks[0] if d)
    second = {d["n"]: d for d in weeks[2]}
    macd = {n: next(p["state"] for p in d["lanes"] if p["name"] == "macd") for n, d in second.items()}
    assert macd == {10: "fly", 11: "away", 12: "away", 13: "away", 14: "away", 15: "away", 16: "away"}
    assert sorted(second[10]["flyers"]) == ["jq", "macd"]
    # both people keep a line all week, so nobody jumps rows
    assert {len(d["lanes"]) for d in weeks[2]} == {2}
    assert [d["n"] for d in weeks[3] if d["flyers"]] == [17]


def test_a_delay_shows_the_new_time_on_every_clock():
    late = {**OUT, "dep_utc_est": "2027-01-10 17:45Z", "arr_utc_est": "2027-01-11 14:33Z"}
    now = "(({depNow: d, arrNow: a}) => [d && [d.date, d.time], a])(v[0].legs[0])"
    # 22:30 in Perth becomes 01:45 the next day; three minutes on arrival is not worth a line
    assert run(now, [trip(1, "macd", [late])], "airport") == [["2027-01-11", "1:45 AM"], None]
    assert run(now, [trip(1, "macd", [late])], "mine") == [["2027-01-10", "12:45 PM"], None]
    assert run(now, [trip(1, "macd", [late])], "utc") == [["2027-01-10", "17:45"], None]
    assert run(now, [trip(1, "macd", [OUT])]) == [None, None]


def test_a_delay_can_break_a_connection():
    second = {**BACK, "dep_utc": "2027-01-11 16:00Z", "arr_utc": "2027-01-12 06:00Z", "seq": 1}
    gaps = "((l) => [l.gap, l.gapNow])(v[0].legs[1])"
    hour = 3600 * 1000
    assert run(gaps, [trip(1, "macd", [OUT, second])]) == [1.5 * hour, 1.5 * hour]
    late = {**OUT, "arr_utc_est": "2027-01-11 17:00Z"}
    assert run(gaps, [trip(1, "macd", [late, second])]) == [1.5 * hour, -1 * hour]


def test_return_before_arrival_is_flagged_but_a_stay_is_not():
    gaps = "v[0].dirs.map((d) => d.legs.map((l) => l.gap))"
    assert run(gaps, [trip(1, "macd", [OUT], [BACK])]) == [[None], [None]]
    early = {**BACK, "dep_utc": "2027-01-11 08:30Z"}
    assert run(gaps, [trip(1, "macd", [OUT], [early])]) == [[None], [-6 * 3600 * 1000]]


def test_trip_with_no_times_still_has_a_place():
    manual = {"seq": 0, "from": "KDEN", "to": "KJAX", "date_local": "2027-03-01", "manual": True}
    assert run("[v[0].first, v[0].last, v[0].legs[0].dep]", [trip(1, "dana", [manual])]) == [
        "2027-03-01",
        "2027-03-01",
        None,
    ]
    assert run("T.spanText('', '')", []) == "Dates not set"
