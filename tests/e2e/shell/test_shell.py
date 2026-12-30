"""Playwright tests for the board shell (template, CSS, main.js, api.js).

Run: pytest tests/e2e/shell -q
Screenshots land in tests/e2e/shell/screenshots/."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHOTS = HERE / "screenshots"
SHOTS.mkdir(exist_ok=True)


def load(page, url, trips=6):
    page.goto(url)
    page.wait_for_selector(".trip")
    assert page.locator(".trip").count() == trips


# ---------- basics ----------


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [(390, 844), (1280, 900)], ids=["390", "1280"])
def test_renders_clean_and_screenshots(make_page, base_url, theme, size):
    page, errors = make_page(width=size[0], height=size[1], theme=theme, mobile=size[0] < 500)
    load(page, base_url + "/")
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == (
        "light" if theme == "light" else None
    )
    assert page.locator("h1").count() == 1
    assert page.locator("main").count() == 1
    # no horizontal scroll
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # every dep/day label stays on one line
    assert page.evaluate("""() => [...document.querySelectorAll('.leg__day,.leg__time')]
        .every(e => e.getBoundingClientRect().height < 2.2 * parseFloat(getComputedStyle(e).lineHeight || 24))""")
    page.screenshot(path=str(SHOTS / f"board-{size[0]}-{theme}.png"), full_page=True)
    assert errors == []


def test_content_of_legs(make_page, base_url):
    page, errors = make_page()
    load(page, base_url + "/")
    # The big banner shows who is in the air, with the countdown and how far along they are
    now = page.locator("#next")
    assert "In the air now" in now.inner_text() and "Alex" in now.inner_text()
    assert "Lands in" in now.inner_text() and "DL1200" in now.inner_text()
    assert now.locator(".track__done").evaluate("e => e.style.width") in ("33%", "34%")
    # status chips exist with text labels
    labels = set(page.locator(".leg .status").all_inner_texts())
    assert {"Airborne", "On ground", "Scheduled", "Landed", "Unverified"} <= labels
    # IATA primary, city secondary, arrival, relative text
    first = page.locator(".leg").first
    txt = first.inner_text()
    assert "DEN" in txt and "JAX" in txt and "Denver" in txt and "Jacksonville" in txt
    assert " left" in txt
    assert "Boeing 737-900" in txt and "6 yrs" in txt and "N841DN" in txt
    # FlightAware: only where fa_url exists, accessible name, safe attrs
    fa = page.get_by_role("link", name="FlightAware for DL1200").first
    assert fa.get_attribute("target") == "_blank" and "noopener" in fa.get_attribute("rel")
    dana = page.locator(".trip", has_text="Dana")
    assert dana.get_by_role("link", name="FlightAware").count() == 0
    assert "Entered by hand" in dana.inner_text()
    assert (
        "Today" in page.locator(".leg__day").first.inner_text()
        or "Yesterday" in page.locator(".leg__day").first.inner_text()
    )
    assert errors == []


def test_edit_remove_only_for_owner(make_page, base_url):
    page, _ = make_page()
    load(page, base_url + "/")
    # "me" is Alex, who has two trips
    assert page.get_by_role("button", name="Edit Alex's trip", exact=False).count() == 2
    assert page.get_by_role("button", name="Remove Alex's trip", exact=False).count() == 2
    assert page.get_by_role("button", name="Edit Bailey's trip", exact=False).count() == 0
    page.get_by_role("button", name="Edit Alex's trip, DEN to JAX").click()
    assert page.evaluate("window.__formCalls") == [["edit", 1]]
    page.get_by_role("button", name="Close stub").click()
    page.get_by_role("button", name="Remove Alex's trip, DEN to JAX").click()
    assert page.evaluate("window.__formCalls")[-1] == ["remove", 1]


def test_touch_targets_44px(make_page, base_url):
    page, _ = make_page(width=390, height=844, mobile=True)
    load(page, base_url + "/")
    small = page.evaluate("""() => [...document.querySelectorAll('.btn, .chip, .theme-toggle')]
        .filter(e => e.offsetParent).map(e => [e.className, Math.round(e.getBoundingClientRect().height)])
        .filter(x => x[1] < 44)""")
    assert small == []


# ---------- keyboard, filter, focus ----------


def test_keyboard_filter(make_page, base_url):
    page, errors = make_page()
    load(page, base_url + "/")
    status = page.locator("#filterStatus")
    assert status.inner_text().strip() == ""
    # reach a token by keyboard only
    for _ in range(60):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.classList.contains('tok')"):
            break
    else:
        pytest.fail("never reached a token button by keyboard")
    code = page.evaluate("document.activeElement.dataset.tok")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.getAttribute('aria-pressed')") == "true"
    assert code in page.locator("#clearFilter").inner_text() and "flights" in status.inner_text()
    assert page.locator(".leg.is-hit").count() >= 1
    assert page.locator(".leg.is-dim").count() >= 1
    assert page.locator("#clearFilter").is_visible()
    # toggle off with the same key
    page.keyboard.press("Enter")
    assert page.locator(".leg.is-hit").count() == 0
    assert page.locator("#clearFilter").is_hidden()
    # Clear button path
    page.keyboard.press("Enter")
    page.locator("#clearFilter").focus()
    page.keyboard.press("Enter")
    assert page.locator(".leg.is-dim").count() == 0
    assert errors == []


def test_calendar_day_filter(make_page, base_url):
    page, _ = make_page()
    load(page, base_url + "/")
    days = page.locator("#calendar button")
    assert days.count() >= 2
    assert "flying" in days.nth(0).get_attribute("aria-label")
    days.nth(0).focus()
    page.keyboard.press("Enter")
    assert days.nth(0).get_attribute("aria-pressed") == "true"
    assert page.locator(".leg.is-hit").count() >= 1
    # trips with nothing that day leave the page, and come back
    assert 0 < page.locator(".trip:visible").count() < 6
    page.keyboard.press("Enter")
    assert page.locator(".trip:visible").count() == 6


def test_person_filter_narrows_trips_and_calendar(make_page, base_url):
    page, errors = make_page()
    load(page, base_url + "/")
    people = page.get_by_role("group", name="Show trips by")
    assert people.get_by_role("button").all_inner_texts()[0] == "Everyone"
    people.get_by_role("button", name="Alex").click()
    assert page.locator(".trip:visible h3").all_inner_texts() == ["Alex", "Alex"]
    assert set(page.locator("#calendar .lane--fly").all_inner_texts()) == {"Alex"}
    people.get_by_role("button", name="Everyone").click()
    assert page.locator(".trip:visible").count() == 6
    assert errors == []


def test_time_switch_changes_every_clock_and_is_remembered(make_page, base_url):
    page, errors = make_page()
    load(page, base_url + "/")
    leg = page.locator(".leg", has_text="JAX").filter(has_text="DEN").first
    times = {}
    for name in ("My time", "Airport time", "UTC"):
        button = page.locator("#timeMode").get_by_role("button", name=name)
        button.click()
        assert button.get_attribute("aria-pressed") == "true"
        times[name] = leg.locator(".leg__time").all_inner_texts()
    assert "M" not in "".join(times["UTC"])  # 24-hour, no AM or PM
    # Denver and Jacksonville are two hours apart, so airport time cannot match UTC at both ends
    assert times["Airport time"] != times["UTC"]
    page.reload()
    page.wait_for_selector(".trip")
    assert page.locator('[data-mode="utc"]').get_attribute("aria-pressed") == "true"
    assert page.locator(".leg", has_text="JAX").first.locator(".leg__time").first.inner_text() in times["UTC"]
    assert errors == []


def test_switching_clocks_drops_a_picked_day(make_page, base_url):
    """The 30th on one clock can be the 31st on the next, so the pick cannot carry over."""
    page, _ = make_page()
    load(page, base_url + "/")
    page.locator("#calendar button").first.click()
    assert page.locator("#clearFilter").is_visible()
    page.locator('[data-mode="utc"]').click()
    assert page.locator("#clearFilter").is_hidden()
    assert page.locator('#calendar button[aria-pressed="true"]').count() == 0
    assert page.locator(".leg.is-dim").count() == 0
    # a person is the same person on every clock
    page.get_by_role("group", name="Show trips by").get_by_role("button", name="Alex").click()
    page.locator('[data-mode="airport"]').click()
    assert page.locator(".trip:visible").count() == 2


def test_picking_a_day_from_a_person_keeps_the_keyboard_there(make_page, base_url):
    page, _ = make_page()
    load(page, base_url + "/")
    page.get_by_role("group", name="Show trips by").get_by_role("button", name="Alex").click()
    day = page.locator("#calendar button").first
    key = day.get_attribute("data-key")
    day.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.dataset.key") == key


def test_retries_do_not_steal_focus(make_page, base_url, harness):
    harness(fail=True)
    page, _ = make_page(clock=True)
    page.goto(base_url + "/")
    page.get_by_role("button", name="Try again").focus()
    for ms in (5500, 10500):  # two automatic retries
        page.clock.run_for(ms)
        page.wait_for_timeout(300)
    assert len(harness.log()) >= 3
    assert page.evaluate("document.activeElement.textContent") == "Try again"


def test_nothing_jumps_when_the_board_arrives(make_page, base_url):
    page, _ = make_page()
    page.add_init_script(
        "window.__shift = 0; new PerformanceObserver(l => { for (const e of l.getEntries())"
        " window.__shift += e.value; }).observe({type: 'layout-shift', buffered: true});"
    )
    load(page, base_url + "/")
    page.wait_for_timeout(500)
    assert page.evaluate("window.__shift") < 0.05


def test_layover_and_impossible_connection(make_page, base_url, harness):
    page, _ = make_page()
    load(page, base_url + "/")
    assert "1h in Atlanta" in page.locator(".legs__stop").all_inner_texts()
    harness(mode="bad_connection")
    page.reload()
    page.wait_for_selector(".trip")
    note = page.locator(".trip .alertbar").inner_text()
    assert note == "Check the date on DL1200. It leaves Atlanta 24h before UA100 lands there."
    harness(mode="late_arrival")
    page.reload()
    page.wait_for_selector(".trip")
    note = page.locator(".trip .alertbar").inner_text()
    assert note == "This connection may be missed. UA100 is now due in Atlanta 1h after DL1200 leaves."
    assert page.locator(".leg__time s").count() == 1


def test_focus_preserved_and_filter_auto_clears(make_page, base_url, harness):
    page, errors = make_page(clock=True)
    load(page, base_url + "/")
    page.locator('button.tok[data-tok="DEN"]').first.focus()
    key = page.evaluate("document.activeElement.dataset.key")
    harness(mode="extra")
    page.clock.run_for(61000)
    page.wait_for_selector(".trip:has-text('Fay')")
    assert page.evaluate("document.activeElement.dataset.key") == key
    # now filter on a code that disappears
    page.locator('button.tok[data-tok="DEN"]').first.click()
    assert page.locator(".leg.is-hit").count() >= 1
    page.locator(".tok", has_text="ATL").first.click()  # ATL only appears in the extra and connection legs
    harness(mode="empty")
    page.clock.run_for(61000)
    page.wait_for_selector(".empty")
    assert page.locator(".leg.is-dim").count() == 0
    assert page.locator("#filters").is_hidden()
    assert page.get_by_role("button", name="Add a trip").count() == 2
    assert errors == []


# ---------- polling ----------


def test_304_keeps_dom_and_sends_etag(make_page, base_url, harness):
    page, _ = make_page(clock=True)
    load(page, base_url + "/")
    page.evaluate("document.querySelector('.trip').__mark = 1")
    page.clock.run_for(61000)
    page.wait_for_timeout(300)
    log = harness.log()
    assert len(log) >= 2 and log[0]["inm"] is None and log[1]["inm"]
    assert page.evaluate("document.querySelector('.trip').__mark") == 1


def test_failed_poll_keeps_board_and_shows_banner(make_page, base_url, harness):
    page, errors = make_page(clock=True)
    load(page, base_url + "/")
    harness(fail=True)
    page.clock.run_for(61000)
    page.wait_for_selector("#staleBanner:not([hidden])")
    assert page.locator(".trip").count() == 6
    assert "Could not refresh the board" in page.locator("#staleText").inner_text()
    harness(fail=False)
    page.get_by_role("button", name="Try again now").click()
    page.wait_for_selector("#staleBanner", state="hidden")
    assert page.locator(".trip").count() == 6
    # the 503 itself is the only console noise allowed
    assert all("503" in e for e in errors), errors


def test_first_load_failure_has_retry(make_page, base_url, harness):
    harness(fail=True)
    page, errors = make_page(clock=True)
    page.goto(base_url + "/")
    page.wait_for_selector("text=Could not load the board")
    assert page.locator(".trip").count() == 0
    harness(fail=False)
    page.get_by_role("button", name="Try again").click()
    page.wait_for_selector(".trip")
    assert page.locator(".trip").count() == 6


def test_polling_pauses_while_dialog_open(make_page, base_url, harness):
    page, _ = make_page(clock=True)
    load(page, base_url + "/")
    n0 = len(harness.log())
    page.get_by_role("button", name="Add a trip").first.click()
    assert page.locator("dialog[open]").count() == 1
    page.clock.run_for(130000)
    page.wait_for_timeout(300)
    assert len(harness.log()) == n0
    page.get_by_role("button", name="Close stub").click()
    page.clock.run_for(4000)  # the held-back poll checks again every 3s
    page.wait_for_timeout(500)
    assert len(harness.log()) > n0


def test_hidden_tab_pauses_polling(make_page, base_url, harness):
    page, _ = make_page(clock=True)
    load(page, base_url + "/")
    n0 = len(harness.log())
    page.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
      document.dispatchEvent(new Event('visibilitychange')); }""")
    page.clock.run_for(180000)
    page.wait_for_timeout(300)
    assert len(harness.log()) == n0


def test_relative_text_updates_without_rerender(make_page, base_url):
    # Midnight rebuilds the board (Today, Tomorrow), so run this where it is about noon.
    hours_to_noon = 12 - time.gmtime().tm_hour
    page, _ = make_page(clock=True, timezone=f"Etc/GMT{-hours_to_noon:+d}" if hours_to_noon else "Etc/GMT")
    load(page, base_url + "/")
    page.evaluate("document.querySelector('.leg').__mark = 7")
    before = page.locator(".leg").first.locator(".leg__rel").inner_text()
    page.clock.fast_forward(30 * 60 * 1000)
    page.clock.run_for(31000)
    after = page.locator(".leg").first.locator(".leg__rel").inner_text()
    assert before != after
    assert page.evaluate("document.querySelector('.leg').__mark") == 7


# ---------- view, theme ----------


def test_map_view_shares_the_filters(make_page, base_url, wait_until):
    page, errors = make_page()
    load(page, base_url + "/")
    assert page.locator("#mapPanel").is_hidden()
    page.get_by_role("button", name="Map").click()
    page.wait_for_selector("#mapPanel:not([hidden])")
    for gone in ("#boardPanel", "#next", "#timeMode"):
        assert page.locator(gone).is_hidden()
    assert page.get_by_role("button", name="Map").get_attribute("aria-pressed") == "true"
    # The map module is loaded with a dynamic import(); on a slow runner it can still be in
    # flight when the panel appears, so wait for the calls instead of reading them at once.
    wait_until(page, "!!window.__mapCalls && window.__mapCalls.some(c => c[0] === 'update')")
    last = "window.__mapCalls.filter(c => c[0] === 'update').at(-1)[1]"
    assert page.evaluate(last) == {"n": 6, "tok": None, "hits": None}
    # picking an airport on the map filters the board too
    page.evaluate("window.__mapOpts.onSelectCode('DEN')")
    assert page.evaluate(last)["tok"] == "DEN" and page.evaluate(last)["hits"] >= 1
    page.get_by_role("button", name="Board").click()
    assert page.locator("#next").is_visible()
    assert page.locator('button.tok[data-tok="DEN"]').first.get_attribute("aria-pressed") == "true"
    page.locator("#clearFilter").click()
    page.get_by_role("button", name="Map").click()
    wait_until(page, f"{last}.hits === null")
    assert errors == []


def test_flying_somewhere_with_the_tab_open_updates_my_time(make_page, base_url):
    page, _ = make_page(clock=True)
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTimezoneOverride", {"timezoneId": "America/New_York"})
    load(page, base_url + "/")
    assert "Eastern" in page.locator('[data-mode="mine"]').inner_text()
    before = page.locator(".leg__time").first.inner_text()
    cdp.send("Emulation.setTimezoneOverride", {"timezoneId": ""})
    cdp.send("Emulation.setTimezoneOverride", {"timezoneId": "America/Los_Angeles"})
    page.clock.run_for(31000)
    assert "Pacific" in page.locator('[data-mode="mine"]').inner_text()
    assert page.locator(".leg__time").first.inner_text() != before


def test_theme_persists_and_first_visit_honours_system(make_page, base_url):
    page, _ = make_page(theme=None, scheme="light")
    load(page, base_url + "/")
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "light"
    page.get_by_role("button", name=" theme. Switch to dark.", exact=False).click()
    assert page.evaluate("localStorage.getItem('wptk-theme')") == "dark"
    page.reload()
    page.wait_for_selector(".trip")
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") is None


def test_gated_and_auth_messages(make_page, base_url, harness):
    page, errors = make_page()
    page.goto(base_url + "/gated?auth=unavailable")
    assert page.get_by_text("This board is members-only").is_visible()
    assert "isn't set up" in page.locator("#authNote").inner_text()
    assert page.locator("#board").count() == 0
    page.goto(base_url + "/?auth=not_member")
    page.wait_for_selector(".trip")
    assert "isn't in the server" in page.locator("#authNote").inner_text()
    assert errors == []


def test_manage_fragment_seeded(make_page, base_url):
    page, _ = make_page()
    page.goto(base_url + "/#manage=12.abc")
    page.wait_for_selector(".trip")
    assert page.evaluate("location.hash") == ""
    assert "Manage link saved" in page.locator("#authNote").inner_text()


# ---------- accessibility ----------


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_axe(make_page, base_url, axe_js, theme):
    page, _ = make_page(theme=theme, bypass_csp=True)  # axe is injected inline
    load(page, base_url + "/")
    page.add_script_tag(content=axe_js)
    res = page.evaluate("""async () => (await axe.run(document, {runOnly: {type: 'tag',
        values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa','best-practice']}})).violations
        .map(v => ({id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target.join(' ')).slice(0, 4)}))""")
    assert res == [], res


def test_reduced_motion_has_no_transitions(make_page, base_url):
    page, _ = make_page(reduced=True)
    load(page, base_url + "/")
    durations = page.evaluate("""() => [...document.querySelectorAll('.btn,.chip,.theme-toggle,.theme-toggle__thumb')]
        .map(e => getComputedStyle(e).transitionDuration).filter(d => d !== '0s')""")
    assert durations == []


def test_contrast_script_passes():
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "contrast_check.py")], capture_output=True, text=True
    )
    assert r.returncode == 0, r.stdout + r.stderr
