/* Hypertracker entry module: state, polling, board render, filters, theme, wiring.
   No innerHTML anywhere: every node is built with createElement and textContent. */
import { fetchTrips } from "./api.js";
import {
  parseStamp, parseUtc, todayAt, dayLabel, legStatus, relativeText, displayCode, plural, fmtIn, duration,
} from "./format.js";
import { arrMs, buildTrips, calendarMonths, depMs, isAirborne, nextUp, placeOf, routeText, spanText } from "./trips.js";

const $ = (id) => document.getElementById(id);
const POLL_MS = 60000;
const THEME_KEY = "wptk-theme";

/* ---------- config ---------- */
function readConfig() {
  const fallback = { user: null, isAdmin: false, discordEnabled: false, gated: false, basePath: "" };
  try {
    const el = $("app-config");
    return Object.assign(fallback, JSON.parse(el ? el.textContent : "{}"));
  } catch (_) {
    return fallback;
  }
}
const cfg = readConfig();

/* ---------- tiny DOM helper ---------- */
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function announce(msg) {
  const el = $("liveMsg");
  if (!el) return;
  el.textContent = "";
  setTimeout(() => { el.textContent = msg; }, 30);
}

/* ---------- theme ---------- */
let map = null;
function currentTheme() {
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}
function syncThemeUi() {
  const light = currentTheme() === "light";
  const label = $("themeLabel");
  if (label) {
    label.textContent = light ? "Light" : "Dark";
    const sr = label.parentElement && label.parentElement.querySelector(".sr-only");
    if (sr) sr.textContent = light ? " theme. Switch to dark." : " theme. Switch to light.";
  }
}
function setTheme(theme) {
  if (theme === "light") document.documentElement.setAttribute("data-theme", "light");
  else document.documentElement.removeAttribute("data-theme");
  try { localStorage.setItem(THEME_KEY, theme); } catch (_) { /* storage blocked */ }
  syncThemeUi();
  if (map) { try { map.setTheme(theme); } catch (_) { /* map must never break the page */ } }
}
const themeToggle = $("themeToggle");
if (themeToggle) themeToggle.addEventListener("click", () => setTheme(currentTheme() === "light" ? "dark" : "light"));
syncThemeUi();

/* ---------- which clock: the viewer's own, each airport's, or UTC ---------- */
let deviceTz = "UTC";
try { deviceTz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch (_) { /* keep UTC */ }
const MODE_KEY = "ht-time";
const MODES = ["mine", "airport", "utc"];
let mode = "mine";
try { const m = localStorage.getItem(MODE_KEY); if (MODES.includes(m)) mode = m; } catch (_) { /* storage blocked */ }

/** "Eastern", or "" when the browser only knows an offset or a long name. */
function zoneName() {
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone: deviceTz, timeZoneName: "longGeneric" }).formatToParts(nowMs());
    const name = (parts.find((p) => p.type === "timeZoneName") || {}).value.replace(/ Time$/, "");
    return name.length > 12 || /\d/.test(name) ? "" : name;
  } catch (_) { return ""; }
}
function syncModeUi() {
  for (const b of document.querySelectorAll("#timeMode [data-mode]")) {
    b.setAttribute("aria-pressed", String(b.getAttribute("data-mode") === mode));
    if (b.getAttribute("data-mode") === "mine") b.textContent = ["My time", zoneName()].filter(Boolean).join(", ");
  }
}
function setMode(next) {
  if (!MODES.includes(next) || next === mode) return;
  mode = next;
  try { localStorage.setItem(MODE_KEY, mode); } catch (_) { /* storage blocked */ }
  syncModeUi();
  if (state.filter.date) state.filter = noFilter(); // a day on one clock can be another day on the next
  renderBoard(true);
}
/** Today's date on the clock in use; airport time takes the offset at that airport. */
function todayOn(offMin) {
  const now = nowMs();
  if (mode === "utc") return new Date(now).toISOString().slice(0, 10);
  return mode === "airport" && offMin != null ? todayAt(now, offMin) : fmtIn(now, deviceTz).date;
}

/* ---------- auth messages ---------- */
const AUTH_MESSAGES = {
  not_member: "That Discord account isn't in the server.",
  denied: "You cancelled the Discord login. Nothing changed.",
  error: "Discord login failed. Try again in a minute.",
  unavailable: "Discord login isn't set up on this board.",
};
function showNotice(text) {
  const el = $("authNote");
  if (!el) return;
  el.textContent = text;
  el.hidden = false;
}
try {
  const auth = new URLSearchParams(location.search).get("auth");
  if (auth && Object.prototype.hasOwnProperty.call(AUTH_MESSAGES, auth)) showNotice(AUTH_MESSAGES[auth]);
} catch (_) { /* no query string support: ignore */ }

/* ---------- state ---------- */
const state = {
  data: null,        // last good /api/trips payload
  etag: null,
  skew: 0,           // server clock minus client clock, ms
  liveUpdatedAt: null, // epoch seconds of the last live-status poll
  lastOk: 0,
  filter: { tok: null, date: null, who: null },
  view: "board",
};
const noFilter = () => ({ tok: null, date: null, who: null });
let identity = null;
let tripForm = null;

const boardEl = $("board");

function nowMs() { return Date.now() + state.skew; }

/* ---------- start ---------- */
async function start() {
  wireStaticHandlers();
  const [idRes, formRes] = await Promise.allSettled([import("./identity.js"), import("./tripForm.js")]);
  if (idRes.status === "fulfilled") {
    identity = idRes.value;
    try {
      const seeded = identity.seedFromFragment && identity.seedFromFragment();
      if (seeded) {
        showNotice("Manage link saved. This browser can now edit that trip.");
        announce("Manage link saved. This browser can now edit that trip.");
      }
    } catch (_) { /* bad fragment: ignore */ }
  }
  if (formRes.status === "fulfilled") {
    try {
      tripForm = formRes.value.createTripForm({
        user: cfg.user,
        getTrips: () => (state.data ? state.data.trips : []),
        onSaved: () => { renderBoard(true); load({ force: true }); },
      });
    } catch (_) { tripForm = null; }
  }
  load();
  setInterval(refreshTimes, 30000);
}

/* ---------- identity helpers ---------- */
function isAdmin() { return !!((state.data && state.data.is_admin) || cfg.isAdmin); }
function canManage(ownerId, tripId) {
  const me = state.data ? state.data.me : null;
  try {
    if (identity && identity.canManage) return !!identity.canManage(ownerId, tripId, { me, isAdmin: isAdmin() });
  } catch (_) { /* fall through */ }
  return isAdmin() || (!!me && me === ownerId);
}

/* ---------- loading and polling ---------- */
let inflight = null;
let ctrl = null;
let timer = null;
let fails = 0;
let lastAttempt = 0;
let loaded = false;
let stale = false;

function dialogOpen() { return !!document.querySelector("dialog[open]"); }

function schedule(ms) {
  clearTimeout(timer);
  timer = null;
  if (document.hidden) return;
  timer = setTimeout(tick, ms == null ? nextDelay() : ms);
}
function nextDelay() {
  if (!loaded && fails > 0) return Math.min(60000, 5000 * 2 ** (fails - 1));
  return POLL_MS;
}
function tick() {
  timer = null;
  if (document.hidden) return;
  if (dialogOpen()) { schedule(3000); return; }
  load();
}

function load({ force = false } = {}) {
  if (inflight && !force) return inflight;
  if (ctrl) ctrl.abort();
  const mine = new AbortController();
  ctrl = mine;
  lastAttempt = Date.now();
  inflight = (async () => {
    try {
      const res = await fetchTrips({ etag: force ? null : state.etag, signal: mine.signal });
      if (mine.signal.aborted) return;
      onSuccess(res);
    } catch (err) {
      if (err && err.aborted) return;
      onFailure(err);
    } finally {
      if (ctrl === mine) { inflight = null; ctrl = null; schedule(); }
    }
  })();
  return inflight;
}

function onSuccess(res) {
  fails = 0;
  state.lastOk = Date.now();
  if (stale) { stale = false; showStale(false); announce("The board is up to date again."); }
  const serverTime = res.serverTime != null ? res.serverTime : (!res.notModified ? res.data.server_time : null);
  if (typeof serverTime === "number") state.skew = serverTime * 1000 - Date.now();
  if (res.liveUpdatedAt != null) state.liveUpdatedAt = res.liveUpdatedAt;
  if (!res.notModified) {
    state.data = res.data;
    state.etag = res.etag;
    if (state.liveUpdatedAt == null) state.liveUpdatedAt = res.data.live_updated_at;
    if (identity && identity.pruneManage) {
      try { identity.pruneManage(new Set(res.data.trips.map((t) => t.id))); } catch (_) { /* ignore */ }
    }
  }
  loaded = true;
  renderBoard(false);
  renderStamp();
}

function onFailure(err) {
  fails += 1;
  if (!loaded) {
    renderLoadError();
    return;
  }
  if (!stale) announce("Could not refresh the board. Showing the last data.");
  stale = true;
  showStale(true);
}

function showStale(on) {
  const banner = $("staleBanner");
  if (!banner) return;
  banner.hidden = !on;
  if (on) {
    const t = state.lastOk ? new Date(state.lastOk).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "earlier";
    $("staleText").textContent = `Could not refresh the board. Showing data from ${t}. Retrying automatically.`;
  }
}

function renderStamp() {
  const el = $("stamp");
  if (!el || !state.lastOk) return;
  const fmt = (ms) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  el.textContent = `Updated ${fmt(state.lastOk)}.`;
}

function renderLoadError() {
  const panel = $("boardPanel");
  if (panel) panel.setAttribute("aria-busy", "false");
  boardEl.replaceChildren(
    h("div", { class: "empty", role: "alert" },
      h("h2", { text: "Could not load the board" }),
      h("button", { type: "button", class: "btn btn--primary", "data-action": "retry", "data-key": "retry", text: "Try again" })),
  );
}

/* ---------- rendering ---------- */
let view = [];        // buildTrips() output for what is on screen
let lastSig = "";
let lastToday = "";
let legRecs = [];     // {el, l, trip, dayEl, labelEl, doneEl, statusEl}
let tripEls = [];     // {el, trip}

function activeKey() {
  const a = document.activeElement;
  if (!a || !a.closest || !a.closest("#boardPanel")) return null;
  return a.getAttribute("data-key");
}
function findByKey(key) {
  for (const el of document.querySelectorAll("[data-key]")) if (el.getAttribute("data-key") === key) return el;
  return null;
}

function renderBoard(force) {
  if (!state.data) return;
  const trips = buildTrips(state.data.trips, nowMs(), mode, deviceTz);
  const today = todayOn(null);
  const sig = JSON.stringify([
    state.data.trips, state.data.me, isAdmin(), trips.map((t) => [t.id, canManage(t.owner, t.id)]), today,
  ]);
  const panel = $("boardPanel");
  if (panel) panel.setAttribute("aria-busy", "false");
  if (!force && sig === lastSig) { refreshTimes(); return; }
  lastSig = sig;
  lastToday = today;
  view = trips;

  const key = activeKey();
  legRecs = [];
  tripEls = trips.map((trip) => ({ trip, el: tripCard(trip) }));
  boardEl.replaceChildren(...(tripEls.length ? tripEls.map((r) => r.el) : [emptyState()]));
  $("filters").hidden = $("calendar").hidden = !trips.length;
  renderPeople();
  renderCalendar();
  renderNext(true);
  applyFilter();
  refreshTimes();
  if (key) {
    const again = findByKey(key);
    if (again) again.focus({ preventScroll: true });
    else { const add = $("openAdd"); if (add) add.focus({ preventScroll: true }); }
  }
}

function emptyState() {
  return h("div", { class: "empty" },
    h("h2", { text: "Nobody is flying right now" }),
    h("button", { type: "button", class: "btn btn--primary", "data-action": "add", "data-key": "add-empty", text: "Add a trip" }));
}

/* The line between two airports. The label is the flight time, or what is left of it. */
function track() {
  const label = h("span", { class: "track__label leg__rel" });
  const done = h("span", { class: "track__done", hidden: true });
  return { el: h("div", { class: "track" }, label, done), label, done };
}
function updateTrack(rec, leg, now) {
  const dep = depMs(leg), arr = arrMs(leg);
  const flying = isAirborne(leg) && dep != null && arr != null;
  const total = parseUtc(leg.arr_utc) - parseUtc(leg.dep_utc);
  setText(rec.label, flying ? relativeText(leg, now) : leg.arr_utc && leg.dep_utc && total > 0 ? duration(total) : "");
  rec.done.hidden = !flying;
  if (flying) rec.done.style.width = `${Math.round(100 * Math.min(1, Math.max(0, (now - dep) / (arr - dep))))}%`;
}

function identLink(leg, key) {
  const ident = leg.flight_no || leg.callsign;
  if (!ident) return null;
  if (typeof leg.fa_url !== "string" || !/^https:\/\//.test(leg.fa_url)) return h("span", { text: ident });
  return h("a", {
    href: leg.fa_url, target: "_blank", rel: "noopener noreferrer",
    "data-key": key, "aria-label": `FlightAware for ${ident}`, text: ident,
  });
}

/* ---- next flight ---- */
let nextKey = "";
let nextRec = null;
function renderNext(force) {
  const sec = $("next");
  const now = nowMs();
  const { airborne, flights } = nextUp(view, now);
  const key = airborne + flights.map((f) => f.key).join();
  if (force || key !== nextKey) {
    nextKey = key;
    sec.hidden = !flights.length;
    if (!flights.length) { nextRec = null; sec.replaceChildren(); return; }
    const [f, ...more] = flights;
    const { leg, trip } = f;
    const line = track();
    const rel = h("p", { class: "next__rel" });
    const end = (side, clock, cls) => h("p", { class: `next__end${cls}` },
      h("strong", { text: clock ? clock.time : "Time not set" }), h("span", { text: placeOf(leg, side) }));
    const codeOf = (side) => h("span", { class: "next__code", text: displayCode(leg[`${side}_iata`], leg[side]) || "?" });
    const mid = h("p", { class: "next__end next__mid" }, h("span", { text: dayLabel(f.day, todayOn((parseStamp(leg.dep_local) || {}).offMin)) }));
    const link = identLink(leg, "next");
    const model = leg.ac_model || leg.ac_type;
    if (link) mid.append(link, model ? `, ${model}` : "");
    const rest = more.map((m) => ({ m, el: h("li") }));
    sec.className = `next c-${trip.color}`;
    sec.replaceChildren(h("div", { class: "wrap next__in" },
      h("div", null, h("h2", { class: "next__title", id: "nextTitle", text: airborne ? "In the air now" : "Next flight" }),
        h("p", { class: "next__who", text: trip.name }), rel),
      h("div", { class: "next__route" },
        codeOf("from"), line.el, codeOf("to"),
        end("from", f.dep, ""), mid, end("to", f.arr, " next__to")),
      rest.length ? h("ul", { class: "next__more" }, rest.map((r) => r.el)) : null));
    nextRec = { leg, rel, line, rest };
  }
  if (!nextRec) return;
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  setText(nextRec.rel, cap(relativeText(nextRec.leg, now)));
  updateTrack(nextRec.line, nextRec.leg, now);
  if (isAirborne(nextRec.leg)) setText(nextRec.line.label, ""); // the countdown is already in big type
  for (const { m, el } of nextRec.rest) {
    const a = displayCode(m.leg.from_iata, m.leg.from) || "?", b = displayCode(m.leg.to_iata, m.leg.to) || "?";
    setText(el, `${m.trip.name}, ${a} to ${b}, ${relativeText(m.leg, now)}`);
  }
}

/* ---- trips ---- */
function tripCard(trip) {
  const id = `trip-${trip.id}`;
  const route = routeText(trip);
  const what = tripSummary(trip.legs[0].leg);
  const tool = (action, text) => h("button", {
    type: "button", class: "btn btn--sm", "data-action": action, "data-trip": trip.id,
    "data-key": `${action}:${trip.id}`, "aria-label": `${text} ${trip.name}'s trip, ${what}`, text,
  });
  const both = trip.dirs.length > 1;
  return h("article", { class: `trip c-${trip.color}`, "aria-labelledby": id },
    h("div", { class: "trip__in" },
      h("div", { class: "trip__who" },
        h("h3", { id, text: trip.name }),
        h("p", { class: "trip__dates", text: spanText(trip.first, trip.last) }),
        route ? h("p", { class: "trip__route", text: route }) : null,
        canManage(trip.owner, trip.id) ? h("div", { class: "trip__tools" }, tool("edit", "Edit"), tool("remove", "Remove")) : null),
      h("div", { class: "trip__dirs" }, trip.dirs.map((d) => h("section", null,
        both || d.dir === "ret" ? h("h4", { text: d.dir === "ret" ? "Return" : "Outbound" }) : null,
        h("ol", { class: "legs" }, d.legs.flatMap((l) => [stopEl(l), legEl(l, trip)])))))));
}

function tripSummary(leg) {
  const a = displayCode(leg.from_iata, leg.from);
  const b = displayCode(leg.to_iata, leg.to);
  if (a && b) return `${a} to ${b}`;
  return leg.flight_no || "trip";
}

/* Between two flights: how long the stop is, or a warning when the dates cannot be right. */
function stopEl(l) {
  if (l.gap == null) return null;
  const city = placeOf(l.leg, "from");
  if (l.gap >= 0) return h("li", { class: "legs__stop", text: `${duration(l.gap)} in ${city}` });
  const a = l.leg.flight_no || "this flight", b = l.prev.flight_no || "the flight before it";
  return h("li", { class: "alertbar", text: `Check the date on ${a}. It leaves ${city} ${duration(-l.gap)} before ${b} lands there.` });
}

function tok(value, key) {
  return h("button", { type: "button", class: "tok", "data-tok": value, "data-key": `tok:${key}`, "aria-pressed": "false", "aria-label": `Find ${value}`, text: value });
}

function legEl(l, trip) {
  const { leg } = l;
  const from = displayCode(leg.from_iata, leg.from), to = displayCode(leg.to_iata, leg.to);
  const dayEl = h("span", { class: "leg__day" });
  const statusEl = h("span", { class: "status" });
  const line = track();
  const end = (side, code, clock, cls) => h("div", { class: `leg__end${cls}` },
    code ? tok(code, `${l.key}-${side}`) : h("span", { class: "tok", text: "?" }),
    h("p", { class: "leg__time", text: clock ? clock.time : "Time not set" }),
    side === "to" && clock && clock.date !== l.day ? h("p", { class: "leg__late", text: dayLabel(clock.date, null) }) : null,
    h("p", { class: "leg__city", text: placeOf(leg, side) }));

  const model = leg.ac_model || leg.ac_type;
  const age = leg.ac_age == null ? "" : `${Math.round(leg.ac_age)} ${plural(Math.round(leg.ac_age), "yr", "yrs")}`;
  const ac = [model, leg.reg, age].filter(Boolean).join(", ")
    || (leg.manual ? "Entered by hand" : leg.unverified ? "Not confirmed against the schedule" : "Aircraft not assigned yet");

  const el = h("li", { class: "leg", "data-leg": l.key },
    h("div", { class: "leg__top" }, dayEl, identLink(leg, `fa:${l.key}`)),
    from || to
      ? h("div", { class: "leg__mid" }, end("from", from, l.dep, ""), line.el, end("to", to, l.arr, " leg__end--to"))
      : h("p", { class: "leg__note", text: leg.unverified ? "This flight is not in the schedule, so the airports are unconfirmed." : "Airports not confirmed yet." }),
    h("div", { class: "leg__foot" }, h("span", { class: "leg__ac" }, h("span", { class: "sr-only", text: "Aircraft: " }), ac), statusEl));
  legRecs.push({ el, l, trip, dayEl, line, statusEl });
  return el;
}

/* Recompute time-dependent text without rebuilding the board. */
function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
function refreshTimes() {
  if (!state.data) return;
  if (lastToday && todayOn(null) !== lastToday) { renderBoard(true); return; }
  const now = nowMs();
  for (const r of legRecs) {
    const { leg, day } = r.l;
    setText(r.dayEl, dayLabel(day, todayOn((parseStamp(leg.dep_local) || {}).offMin)) || "Date not set");
    updateTrack(r.line, leg, now);
    const st = legStatus(leg, now);
    const cls = `status status--${st.key}`;
    if (r.statusEl.className !== cls) r.statusEl.className = cls;
    setText(r.statusEl, st.label);
  }
  renderNext(false);
}

/* ---- people and calendar ---- */
function renderPeople() {
  const people = [...new Map(view.map((t) => [t.owner, t])).values()];
  if (state.filter.who && !people.some((p) => p.owner === state.filter.who)) state.filter = noFilter();
  const chip = (who, key, ...kids) => h("button", { type: "button", class: "chip", "data-who": who, "data-key": key, "aria-pressed": "false" }, kids);
  $("people").hidden = people.length < 2;
  $("people").replaceChildren(chip("", "who:", "Everyone"),
    ...people.map((p) => chip(p.owner, `who:${p.owner}`, h("span", { class: `swatch c-${p.color}`, "aria-hidden": "true" }), p.name)));
}

const MONTH = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
function renderCalendar() {
  const { who } = state.filter;
  const today = todayOn(null);
  const dayEl = (d) => {
    if (!d) return h("div", { class: "day day--blank" });
    const n = d.flyers.length
      ? h("button", { type: "button", class: "day__n", "data-date": d.iso, "data-key": `day:${d.iso}`, "aria-pressed": "false", "aria-label": `${dayLabel(d.iso, null)}, ${d.flyers.join(" and ")} flying`, text: d.n })
      : h("span", { class: "day__n", text: d.n });
    return h("div", { class: `day${d.iso === today ? " day--today" : ""}` }, n,
      d.lanes.map((p) => h("span", { class: `lane c-${p.color}${p.state ? ` lane--${p.state}` : ""}`, "aria-hidden": "true", text: p.state === "fly" ? p.name : "" })));
  };
  $("calendar").replaceChildren(...calendarMonths(who ? view.filter((t) => t.owner === who) : view).map((m) =>
    h("section", { class: "month" },
      h("h3", { text: MONTH.format(Date.UTC(m.year, m.month, 1)) }),
      h("div", { class: "month__grid" },
        ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((w) => h("span", { class: "month__wd", "aria-hidden": "true", text: w })),
        m.weeks.flat().map(dayEl)))));
}

/* ---------- filter ---------- */
function legMatches(r, f) {
  const { leg, day } = r.l;
  if (f.who) return r.trip.owner === f.who;
  if (f.date) return day === f.date;
  if (!f.tok) return true;
  const t = f.tok.toUpperCase();
  return [leg.flight_no, leg.from, leg.from_iata, leg.to, leg.to_iata].some((v) => v && String(v).toUpperCase() === t);
}

/* Flights that match keep their card, others on the same trip step back, and trips with no
   match leave the page until the filter is cleared. */
function applyFilter() {
  const f = state.filter;
  const active = !!(f.tok || f.date || f.who);
  const what = f.tok || (f.date ? dayLabel(f.date, null) : "");
  let hits = 0;
  const kept = new Set();
  for (const r of legRecs) {
    const m = legMatches(r, f);
    if (m) { hits += 1; kept.add(r.trip); }
    r.el.classList.toggle("is-hit", active && m);
    r.el.classList.toggle("is-dim", active && !m);
  }
  if (active && !hits) {
    state.filter = noFilter();
    const text = legRecs.length ? `Nothing matches ${what} any more. Filter cleared.` : "";
    renderCalendar();
    applyFilter();
    setText($("filterStatus"), text);
    if (text) announce(text);
    return;
  }
  for (const { el, trip } of tripEls) el.hidden = active && !kept.has(trip);
  for (const b of boardEl.querySelectorAll("button.tok")) {
    b.setAttribute("aria-pressed", String(!!f.tok && b.getAttribute("data-tok").toUpperCase() === f.tok.toUpperCase()));
  }
  for (const b of $("people").children) b.setAttribute("aria-pressed", String((f.who || "") === b.getAttribute("data-who")));
  for (const b of $("calendar").querySelectorAll("button")) b.setAttribute("aria-pressed", String(f.date === b.getAttribute("data-date")));
  $("clearFilter").hidden = !what;
  setText($("clearFilter"), `Clear ${what}`);
  setText($("filterStatus"), what ? `${hits} of ${legRecs.length} ${plural(legRecs.length, "flight", "flights")}` : "");
  syncMap();
}

function setFilter(next) {
  const whoChanged = (next.who || null) !== state.filter.who;
  state.filter = { ...noFilter(), ...next };
  if (whoChanged) renderCalendar();
  applyFilter();
}
function toggleTok(code) {
  const cur = state.filter.tok;
  setFilter(cur && cur.toUpperCase() === code.toUpperCase() ? {} : { tok: code });
}
function toggleDate(d) { setFilter(state.filter.date === d ? {} : { date: d }); }

/* ---------- map ---------- */
let mapMod = null;
let mapDirty = true;

function allLegs() {
  const out = [];
  if (state.data) for (const t of state.data.trips) out.push(...(t.out || []), ...(t.ret || []));
  return out;
}
/* The map matches airport filters on ICAO codes, so translate a displayed IATA code. */
function mapFilter() {
  const f = state.filter;
  let tok = f.tok;
  if (tok) {
    const up = tok.toUpperCase();
    for (const l of allLegs()) {
      if (l.from_iata && l.from_iata.toUpperCase() === up && l.from) { tok = l.from; break; }
      if (l.to_iata && l.to_iata.toUpperCase() === up && l.to) { tok = l.to; break; }
    }
  }
  return { tok, date: f.date };
}
/* The map hands back ICAO codes or flight numbers; show what the board shows. */
function displayFor(code) {
  const up = String(code).toUpperCase();
  for (const l of allLegs()) {
    if (l.from && l.from.toUpperCase() === up) return displayCode(l.from_iata, l.from);
    if (l.to && l.to.toUpperCase() === up) return displayCode(l.to_iata, l.to);
  }
  return String(code);
}

function syncMap() {
  if (!map || !state.data) { mapDirty = true; return; }
  if (state.view !== "map") { mapDirty = true; return; }
  try { map.update(state.data.trips, mapFilter()); mapDirty = false; } catch (_) { /* ignore */ }
}

async function ensureMap() {
  if (map) return map;
  try {
    mapMod = mapMod || await import("./map.js");
    map = mapMod.createMap($("map"), {
      onSelectCode: (code) => { if (code) toggleTok(displayFor(code)); },
      onSelectDate: (d) => {
        const cur = state.filter.date;
        if ((d || null) !== cur) setFilter(d ? { date: d } : {});
      },
    });
    map.setTheme(currentTheme());
  } catch (_) {
    map = null;
    const panel = $("mapPanel");
    if (panel && !panel.querySelector(".notice")) {
      panel.append(h("p", { class: "notice", role: "alert", text: "The map didn't load. The board still works." }));
    }
  }
  return map;
}

async function setView(view) {
  state.view = view;
  const isMap = view === "map";
  $("viewBoard").setAttribute("aria-pressed", String(!isMap));
  $("viewMap").setAttribute("aria-pressed", String(isMap));
  $("boardPanel").hidden = isMap;
  $("mapPanel").hidden = !isMap;
  if (isMap) {
    const m = await ensureMap();
    if (m && state.view === "map") {
      try { m.setTheme(currentTheme()); m.show(); } catch (_) { /* ignore */ }
      syncMap();
    }
  } else if (map) {
    try { map.hide(); } catch (_) { /* ignore */ }
  }
}

/* ---------- static handlers ---------- */
function wireStaticHandlers() {
  $("viewBoard").addEventListener("click", () => setView("board"));
  $("viewMap").addEventListener("click", () => setView("map"));
  $("clearFilter").addEventListener("click", () => {
    setFilter({});
    /* Clear hides itself, so hand focus to a stable control. */
    const first = boardEl.querySelector("button.tok");
    if (first) first.focus({ preventScroll: true });
    else $("openAdd").focus();
  });
  $("retryNow").addEventListener("click", () => { announce("Trying again."); load({ force: true }); });
  $("calendar").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) toggleDate(b.getAttribute("data-date"));
  });
  $("people").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) setFilter({ who: b.getAttribute("data-who") || null });
  });
  $("timeMode").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) setMode(b.getAttribute("data-mode"));
  });
  syncModeUi();
  $("openAdd").addEventListener("click", openAdd);

  boardEl.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || !boardEl.contains(b)) return;
    if (b.classList.contains("tok")) { toggleTok(b.getAttribute("data-tok")); return; }
    const action = b.getAttribute("data-action");
    if (action === "add") openAdd();
    else if (action === "retry") { announce("Trying again."); load({ force: true }); }
    else if (action === "edit" || action === "remove") {
      const id = Number(b.getAttribute("data-trip"));
      if (!tripForm) { announce("The trip form didn't load. Reload the page and try again."); return; }
      try {
        if (action === "edit") tripForm.openEdit(id);
        else tripForm.openConfirmRemove(id);
      } catch (_) { announce("Something went wrong opening that. Reload the page and try again."); }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { clearTimeout(timer); timer = null; return; }
    const age = Date.now() - lastAttempt;
    if (age >= POLL_MS) load();
    else schedule(POLL_MS - age);
    refreshTimes();
  });
  /* A dialog closing can have held a poll back: catch up if one is overdue. */
  document.addEventListener("close", (e) => {
    if (e.target && e.target.tagName === "DIALOG" && !document.hidden && Date.now() - lastAttempt >= POLL_MS) load();
  }, true);
}

function openAdd() {
  if (!tripForm) { announce("The trip form didn't load. Reload the page and try again."); return; }
  try { tripForm.openNew(); } catch (_) { announce("Something went wrong opening the form. Reload the page and try again."); }
}

/* Members-only page or login page: no board to wire. */
if (!cfg.gated && boardEl) start();
