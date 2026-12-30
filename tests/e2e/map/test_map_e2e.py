"""Playwright tests for app/static/js/map.js, on a tiny local server with sample trips."""

import http.server
import itertools
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

HERE = Path(__file__).resolve().parent
STATIC = HERE.parents[2] / "app" / "static"
HARNESS = HERE / "harness"
SHOTS = HERE / "screenshots"


class _Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = path.split("?", 1)[0].split("#", 1)[0]
        if path == "/":
            return str(HARNESS / "index.html")
        for prefix, root in (("/static/", STATIC), ("/harness/", HARNESS)):
            if path.startswith(prefix):
                return str(root / path[len(prefix) :])
        return str(HARNESS / "__missing__")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def base_url():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def open_map(browser, base_url):
    contexts = []

    def factory(data="SAMPLE", size=(1100, 900), theme="dark"):
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
        contexts.append(ctx)
        page = ctx.new_page()
        page.set_default_timeout(8000)
        page.outside = []
        page.errors = []
        page.on("request", lambda r: None if r.url.startswith(base_url) else page.outside.append(r.url))
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(f"{base_url}/?theme={theme}")
        page.wait_for_function("window.H && window.H.ready")
        page.evaluate("document.fonts.ready")
        page.evaluate("(d) => { H.m.show(); H.update(d); }", data)
        return page

    yield factory
    for c in contexts:
        c.close()


def boxes(page, selector):
    return page.evaluate(
        """(s) => [...document.querySelectorAll(s)].map(e => { const r = e.getBoundingClientRect();
            return {t: e.textContent, l: r.left, r: r.right, top: r.top, b: r.bottom}; })""",
        selector,
    )


def codes(page):
    return sorted(b["t"] for b in boxes(page, ".map__code"))


def degrees_across(page):
    return float(page.locator(".map__stage svg").get_attribute("viewBox").split()[2])


@pytest.mark.parametrize("size", [(1100, 900), (390, 844)], ids=["desktop", "mobile"])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_draws_every_airport_inside_the_frame(open_map, size, theme):
    page = open_map(size=size, theme=theme)
    assert codes(page) == ["ATL", "DEN", "JAX", "LAX", "SYD"]
    stage = boxes(page, ".map__stage")[0]
    for b in boxes(page, ".map__dot"):
        assert (
            stage["l"] <= b["l"]
            and b["r"] <= stage["r"]
            and stage["top"] <= b["top"]
            and b["b"] <= stage["b"]
        )
    assert page.locator(".map__route").count() == 4
    page.screenshot(
        path=str(SHOTS / f"map-{theme}-{'mobile' if size[0] < 500 else 'desktop'}.png"), full_page=True
    )
    assert page.errors == []
    assert page.outside == []  # no tiles, no library, nothing from other sites


def test_labels_do_not_cover_each_other(open_map):
    page = open_map()
    for a, b in itertools.combinations(boxes(page, ".map__code, .map__name"), 2):
        w = min(a["r"], b["r"]) - max(a["l"], b["l"])
        h = min(a["b"], b["b"]) - max(a["top"], b["top"])
        assert w <= 0.5 or h <= 0.5, (a, b)


def test_frame_follows_what_stands_out(open_map):
    page = open_map("DOMESTIC")
    assert degrees_across(page) < 80  # three US airports do not need the whole world
    page.evaluate("H.update('SAMPLE')")
    wide = degrees_across(page)
    assert wide > 100
    # tracing one trip zooms to it, and pressing it again goes back
    first = page.locator(".map__trip").first
    first.click()
    assert first.get_attribute("aria-pressed") == "true"
    assert degrees_across(page) < 80
    assert page.locator(".map__route.is-on").count() == 3 and page.locator(".map__route.is-off").count() == 1
    first.click()
    assert degrees_across(page) == pytest.approx(wide)
    assert page.locator(".map__route.is-on").count() == 0


def test_filter_from_the_board(open_map):
    page = open_map()
    page.locator(".map__trip").first.click()
    page.evaluate("H.update('SAMPLE', {tok: 'SYD', hits: ['2-out-0']})")
    assert page.locator('.map__trip[aria-pressed="true"]').count() == 0  # the filter takes over
    assert page.locator(".map__route.is-on").get_attribute("data-key") == "2-out-0"
    assert page.locator('.map__pin[data-code="SYD"]').get_attribute("aria-pressed") == "true"


def test_airports_are_buttons(open_map):
    page = open_map()
    pin = page.get_by_role("button", name="DEN, Denver Intl, Denver")
    pin.focus()
    page.keyboard.press("Enter")
    pin.locator(".map__code").click()
    assert page.evaluate("H.calls") == ["DEN", "DEN"]
    # a refresh of the board must not lose the keyboard's place
    pin.focus()
    page.evaluate("H.update('SAMPLE')")
    assert page.evaluate("document.activeElement.dataset.code") == "DEN"
    items = page.locator("ul li").all_inner_texts()
    assert "Alex, DL1200 JAX to ATL, in the air" in items


def test_pacific_crossing_is_one_line(open_map):
    page = open_map("DATELINE")
    for a, b in [((33.94, -118.41), (-33.95, 151.18)), ((21.32, -157.92), (35.76, 140.39))]:
        path = page.evaluate("([a, b]) => H.gcPath(...a, ...b)", [a, b])
        assert path[0] == pytest.approx(a) and path[-1][0] == pytest.approx(b[0])
        assert max(abs(q[1] - p[1]) for p, q in itertools.pairwise(path)) < 20
    assert page.evaluate("H.gcPath(10, 10, 10, 10)") == []
    assert len(page.evaluate("H.gcPath(0, 0, 0, 180)")) == 4
    # Los Angeles, Honolulu, Tokyo and Sydney sit side by side, cut nowhere near the Pacific
    pins = sorted(page.locator(".map__pin").all(), key=lambda p: p.bounding_box()["x"])
    assert [p.get_attribute("data-code") for p in pins] == ["NRT", "SYD", "HNL", "LAX"]


def test_unwrap_keeps_far_apart_routes_together(open_map):
    page = open_map()
    out = page.evaluate("H.unwrap([[[0, 170], [0, 190]], [[0, -175], [0, -160]]])")
    assert out == [[[0, 170], [0, 190]], [[0, 185], [0, 200]]] or out == [
        [[0, -190], [0, -170]],
        [[0, -175], [0, -160]],
    ]


def test_empty_hide_and_destroy(open_map):
    page = open_map("NONE")
    assert page.locator(".map__empty").is_visible()
    page.evaluate("H.update('OTHER_SET')")
    assert page.locator(".map__empty").is_hidden()
    page.evaluate("H.m.hide()")
    assert not page.locator(".map__stage").is_visible()
    page.evaluate("H.m.show(); H.m.destroy()")
    assert page.locator("#host > *").count() == 0
    assert page.errors == []


def test_a_traced_trip_is_never_split_across_the_edges(open_map):
    page = open_map("GLOBE")
    page.locator('.map__trip[data-trip="11"]').click()
    stage = boxes(page, ".map__stage")[0]
    shown = page.locator(".map__pin:not(.is-off)")
    assert sorted(p.get_attribute("data-code") for p in shown.all()) == ["AUS", "LAX", "SYD"]
    xs = {p.get_attribute("data-code"): p.bounding_box()["x"] for p in shown.all()}
    assert stage["l"] < xs["SYD"] < xs["LAX"] < xs["AUS"] < stage["r"]
    assert degrees_across(page) < 260


def test_a_route_over_the_pole_stays_in_the_frame(open_map):
    page = open_map("POLAR")
    stage, route = boxes(page, ".map__stage")[0], boxes(page, ".map__route")[0]
    assert stage["top"] < route["top"] and route["b"] < stage["b"]


def test_countdowns_move_and_a_trace_survives_new_data(open_map):
    page = open_map("SAMPLE")
    now = "Date.parse('2026-10-10T00:00:00Z')"
    page.evaluate(f"H.update('SAMPLE', {{tok: 'DEN', hits: ['1-out-1', '1-ret-0'], now: {now}}})")
    first = page.locator(".map__trip").first
    first.click()
    page.evaluate(f"H.update('SAMPLE', {{tok: 'DEN', hits: ['1-out-1', '1-ret-0'], now: {now} + 60000}})")
    assert first.get_attribute("aria-pressed") == "true"  # same filter, newer data
    page.evaluate("H.update('SAMPLE', {tok: 'LAX', hits: ['2-out-0']})")
    assert page.locator('.map__trip[aria-pressed="true"]').count() == 0  # a new filter takes over
    page.evaluate("document.querySelector('.map__pin').__mark = 1; H.m.tick(Date.now())")
    assert page.evaluate("document.querySelector('.map__pin').__mark") == 1  # no redraw for a countdown
