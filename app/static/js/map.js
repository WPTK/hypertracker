/* Route map: every trip on one drawn world, in its person's color. No tiles, no library, no
 * outside requests.
 *
 *   createMap(containerEl, { onSelectCode(code) }) -> { update(trips, opts), tick(now), show(), hide(), destroy() }
 *
 * trips is buildTrips() output. opts = { now, tok, hits, filter }: tok is the picked airport
 * code, hits a Set of flight keys to stand out (null when nothing is filtered) and filter a
 * string that changes when the filter does. tick() only moves the countdowns. The map frames
 * whatever stands out, or else every route. Longitudes are unwrapped, so a Pacific crossing is
 * one line and the world is cut where nobody is flying.
 */
import { LAND } from "./land.js";
import { displayCode } from "./format.js";
import { isAirborne, routeText, spanText, whenText } from "./trips.js";

const SVG = "http://www.w3.org/2000/svg";
const MIN_SPAN = 24;   // degrees across: the closest the map zooms in
const TOP = -112, BOTTOM = 68;   // Miller y of about 80 north and 58 south

/* ---------- geometry (pure; exported for tests) ---------- */
const rad = (d) => (d * Math.PI) / 180;
const deg = (r) => (r * 180) / Math.PI;
export const millerY = (lat) => -deg(1.25 * Math.log(Math.tan(Math.PI / 4 + 0.4 * rad(lat))));

/** Great-circle path as [lat, lon] points with no jump at the dateline; [] when the ends are the same. */
export function gcPath(lat1, lon1, lat2, lon2) {
  const p1 = [rad(lat1), rad(lon1)], p2 = [rad(lat2), rad(lon2)];
  const h = Math.sin((p1[0] - p2[0]) / 2) ** 2 + Math.cos(p1[0]) * Math.cos(p2[0]) * Math.sin((p1[1] - p2[1]) / 2) ** 2;
  const d = 2 * Math.asin(Math.min(1, Math.sqrt(h)));
  if (!(d > 1e-9)) return [];
  /* Exactly opposite points have no single shortest path: go over the north pole. */
  if (Math.PI - d < 1e-6) return [[lat1, lon1], [89, lon1], [89, lon2], [lat2, lon2]];
  const n = Math.max(8, Math.min(96, Math.ceil(deg(d) / 2)));
  const pts = [];
  let prev = lon1;
  for (let i = 0; i <= n; i += 1) {
    const A = Math.sin((1 - i / n) * d) / Math.sin(d), B = Math.sin((i / n) * d) / Math.sin(d);
    const x = A * Math.cos(p1[0]) * Math.cos(p1[1]) + B * Math.cos(p2[0]) * Math.cos(p2[1]);
    const y = A * Math.cos(p1[0]) * Math.sin(p1[1]) + B * Math.cos(p2[0]) * Math.sin(p2[1]);
    const z = A * Math.sin(p1[0]) + B * Math.sin(p2[0]);
    let lon = deg(Math.atan2(y, x));
    lon += 360 * Math.round((prev - lon) / 360);
    prev = lon;
    pts.push([deg(Math.atan2(z, Math.hypot(x, y))), lon]);
  }
  return pts;
}

/** Shift each path by whole turns so that together they span as few degrees as possible. */
export function unwrap(paths) {
  const mids = paths.map((p) => (p[0][1] + p[p.length - 1][1]) / 2);
  let best = null;
  for (const c of mids) {
    const shifts = mids.map((m) => 360 * Math.round((c - m) / 360));
    const xs = paths.flatMap((p, i) => p.map(([, lon]) => lon + shifts[i]));
    const min = Math.min(...xs), max = Math.max(...xs);
    if (!best || max - min < best.max - best.min - 1e-6) best = { shifts, min, max };
  }
  return paths.map((p, i) => p.map(([lat, lon]) => [lat, lon + best.shifts[i]]));
}

/* ---------- module ---------- */
function make(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
function svg(tag, attrs, parent) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.append(n);
  return n;
}
const located = (l) => [l.from_lat, l.from_lon, l.to_lat, l.to_lon].every(Number.isFinite);
const overlap = (a, b) => Math.max(0, Math.min(a.r, b.r) - Math.max(a.l, b.l)) * Math.max(0, Math.min(a.b, b.b) - Math.max(a.t, b.t));

export function createMap(containerEl, { onSelectCode = () => {} } = {}) {
  let trips = [], opts = { now: Date.now(), tok: null, hits: null, filter: "" };
  let whens = [];         // [{trip, el}]: the countdown under each name
  let picked = null;      // trip id picked under the map
  let routes = [];        // [{key, leg, trip, gc, path}]: gc as computed, path as laid out for this frame
  let shown = false;

  containerEl.className = "map";
  containerEl.hidden = true;
  const stage = make("div", "map__stage");
  const drawing = svg("svg", { "aria-hidden": "true", focusable: "false" }, stage);
  const defs = svg("defs", {}, drawing);
  svg("path", { id: "land", d: LAND, "fill-rule": "evenodd" }, defs);
  for (const turn of [-3600, 0, 3600]) svg("use", { href: "#land", class: "map__land", transform: `scale(.1) translate(${turn})` }, drawing);
  const lines = svg("g", {}, drawing);
  const pins = make("div", "map__pins");
  const empty = make("p", "map__empty", "No routes to show yet.");
  stage.append(pins, empty);
  const keyEl = make("div", "map__key");
  keyEl.setAttribute("role", "group");
  keyEl.setAttribute("aria-label", "Trace one trip");
  const list = make("ul", "sr-only");
  list.setAttribute("aria-label", "Flights shown on the map");
  containerEl.replaceChildren(stage, keyEl, list);

  const standsOut = (r) => (picked != null ? r.trip.id === picked : !opts.hits || opts.hits.has(r.key));

  function draw() {
    if (!shown) return;
    const W = stage.clientWidth;
    empty.hidden = routes.length > 0;
    lines.replaceChildren();
    const focusCode = document.activeElement && pins.contains(document.activeElement) ? document.activeElement.dataset.code : null;
    pins.replaceChildren();
    if (!W) return;

    /* Lay the routes that stand out side by side, then bring each of the others round to them. */
    const front = routes.filter(standsOut);
    const lead = front.length ? front : routes;
    const laid = lead.length ? unwrap(lead.map((r) => r.gc)) : [];
    const lons = laid.flat().map((p) => p[1]);
    const middle = lons.length ? (Math.min(...lons) + Math.max(...lons)) / 2 : 0;
    for (const r of routes) {
      const i = lead.indexOf(r);
      const turn = 360 * Math.round((middle - (r.gc[0][1] + r.gc[r.gc.length - 1][1]) / 2) / 360);
      r.path = i >= 0 ? laid[i] : r.gc.map(([lat, lon]) => [lat, lon + turn]);
    }

    /* frame */
    const pts = lead.flatMap((r) => r.path.map(([lat, lon]) => [lon, millerY(lat)]));
    if (!pts.length) pts.push([-60, millerY(-35)], [60, millerY(60)]);
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    const box = { l: Math.min(...xs), r: Math.max(...xs), t: Math.min(...ys), b: Math.max(...ys) };
    const pad = W < 520 ? 38 : 64;
    /* On a phone, routes that run east to west would leave most of a tall frame empty. */
    stage.style.height = W < 520 ? `${Math.round(Math.min(420, Math.max(240, (box.b - box.t) * (W - 2 * pad) / Math.max(box.r - box.l, MIN_SPAN) + 3 * pad)))}px` : "";
    const H = stage.clientHeight;
    const scale = Math.min((W - 2 * pad) / Math.max(box.r - box.l, MIN_SPAN), (H - 2 * pad) / Math.max(box.b - box.t, MIN_SPAN * H / W));
    const w = W / scale, h = H / scale;
    const x0 = (box.l + box.r - w) / 2;
    let y0 = (box.t + box.b - h) / 2;
    /* Stay within the drawn land, unless a route itself goes past it. */
    const top = Math.min(TOP, box.t - pad / scale), bottom = Math.max(BOTTOM, box.b + pad / scale);
    y0 = h >= bottom - top ? (top + bottom - h) / 2 : Math.min(bottom - h, Math.max(top, y0));
    drawing.setAttribute("viewBox", `${x0} ${y0} ${w} ${h}`);
    const px = (lat, lon) => [(lon - x0) * scale, (millerY(lat) - y0) * scale];

    /* routes: the ones that stand out are drawn last, on top */
    const active = picked != null || !!opts.hits;
    for (const r of [...routes].sort((a, b) => standsOut(a) - standsOut(b))) {
      const on = standsOut(r);
      svg("path", {
        class: `map__route c-${r.trip.color}${active ? (on ? " is-on" : " is-off") : ""}${isAirborne(r.leg) ? " is-airborne" : ""}`,
        "data-key": r.key,
        d: "M" + r.path.map(([lat, lon]) => `${lon.toFixed(2)} ${millerY(lat).toFixed(2)}`).join("L"),
      }, lines);
    }

    /* airports: one real button each, placed once per spot */
    const spots = new Map();
    for (const r of routes) {
      for (const [side, at] of [["from", r.path[0]], ["to", r.path[r.path.length - 1]]]) {
        const code = displayCode(r.leg[`${side}_iata`], r.leg[side]);
        const [x, y] = px(...at);
        const id = `${code}@${Math.round(x)}`;
        const s = spots.get(id) || { code, x, y, on: false, place: [r.leg[`${side}_name`], r.leg[`${side}_city`]].filter(Boolean).join(", ") };
        s.on = s.on || standsOut(r);
        spots.set(id, s);
      }
    }
    const inView = [...spots.values()].filter((s) => s.x > 6 && s.x < W - 6 && s.y > 6 && s.y < H - 6).sort((a, b) => b.on - a.on);
    const taken = inView.map((s) => ({ l: s.x - 8, r: s.x + 8, t: s.y - 8, b: s.y + 8 }));
    const along = routes.flatMap((r) => r.path.map((p) => px(...p)));

    /* names on the routes, on the longest flight each way */
    const named = new Set();   // there and back on the same route needs one name, not two
    for (const trip of trips) {
      for (const d of trip.dirs) {
        const mine = routes.filter((r) => r.trip === trip && r.dir === d.dir && standsOut(r)).sort((a, b) => b.path.length - a.path.length)[0];
        const both = mine && [trip.owner, ...[mine.leg.from, mine.leg.to].sort()].join();
        if (!mine || named.has(both)) continue;
        named.add(both);
        const tag = make("span", `map__name c-${trip.color}`, trip.name);
        tag.setAttribute("aria-hidden", "true");
        pins.append(tag);
        const tw = tag.offsetWidth / 2, th = tag.offsetHeight / 2;
        for (const f of [0.5, 0.4, 0.6, 0.3, 0.7, null]) {
          if (f == null) { tag.remove(); break; }
          const [x, y] = px(...mine.path[Math.round(f * (mine.path.length - 1))]);
          const rect = { l: x - tw, r: x + tw, t: y - th, b: y + th };
          if (rect.l < 4 || rect.r > W - 4 || rect.t < 4 || rect.b > H - 4 || taken.some((o) => overlap(o, rect) > 0)) continue;
          tag.style.left = `${x}px`; tag.style.top = `${y}px`;
          taken.push(rect);
          break;
        }
      }
    }

    const seen = new Set();
    for (const s of inView) {
      const b = make("button", `map__pin${s.on ? "" : " is-off"}`);
      b.type = "button";
      b.dataset.code = s.code;
      b.style.left = `${s.x}px`; b.style.top = `${s.y}px`;
      const label = make("span", "map__code", s.code);
      b.append(make("span", "map__dot"), label);
      if (seen.has(s.code)) { b.tabIndex = -1; b.setAttribute("aria-hidden", "true"); }
      seen.add(s.code);
      b.setAttribute("aria-label", s.place ? `${s.code}, ${s.place}` : s.code);
      b.setAttribute("aria-pressed", String(!!opts.tok && opts.tok.toUpperCase() === s.code));
      b.addEventListener("click", () => { picked = null; onSelectCode(s.code); });
      pins.append(b);
      /* try eight places round the dot and keep the one that covers least */
      const lw = label.offsetWidth, lh = label.offsetHeight;
      let best = null;
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, -1], [0, 1], [1, -1], [-1, -1], [1, 1], [-1, 1]]) {
        const gap = dx && dy ? 7 : 11;
        const l = s.x + (dx > 0 ? gap : dx < 0 ? -gap - lw : -lw / 2), t = s.y + (dy > 0 ? gap : dy < 0 ? -gap - lh : -lh / 2);
        const rect = { l, r: l + lw, t, b: t + lh };
        let cost = l < 2 || rect.r > W - 2 || t < 2 || rect.b > H - 2 ? 1e6 : 0;
        for (const o of taken) cost += 20 * overlap(o, rect);
        for (const [x, y] of along) if (x > l - 2 && x < rect.r + 2 && y > t - 2 && y < rect.b + 2) cost += 60;
        if (!best || cost < best.cost) best = { cost, rect };
      }
      taken.push(best.rect);
      label.style.left = `${best.rect.l - s.x}px`; label.style.top = `${best.rect.t - s.y}px`;
      if (s.code === focusCode && b.tabIndex >= 0) b.focus({ preventScroll: true });
    }
  }

  function tick(now) {
    for (const { trip: t, el } of whens) {
      const text = [spanText(t.first, t.last), whenText(t, now)].filter(Boolean).join(", ");
      if (el.textContent !== text) el.textContent = text;
    }
  }

  function drawKey() {
    whens = [];
    keyEl.replaceChildren(...trips.map((t) => {
      const b = make("button", `map__trip c-${t.color}`);
      b.type = "button";
      b.dataset.trip = t.id;
      b.setAttribute("aria-pressed", String(picked === t.id));
      const when = make("span");
      whens.push({ trip: t, el: when });
      b.append(make("b", null, t.name), make("span", null, routeText(t)), when);
      b.addEventListener("click", () => {
        picked = picked === t.id ? null : t.id;
        for (const other of keyEl.children) other.setAttribute("aria-pressed", String(Number(other.dataset.trip) === picked));
        draw();
      });
      return b;
    }));
    tick(opts.now);
  }

  const resized = new ResizeObserver(() => requestAnimationFrame(draw)); // draw() may change the height it observes
  resized.observe(stage);

  return {
    update(nextTrips, nextOpts) {
      const focused = document.activeElement && keyEl.contains(document.activeElement) ? document.activeElement.dataset.trip : null;
      if (nextOpts.filter !== opts.filter || !nextTrips.some((t) => t.id === picked)) picked = null;
      trips = nextTrips;
      opts = nextOpts;
      const legs = trips.flatMap((trip) => trip.dirs.flatMap((d) => d.legs.map((l) => ({ key: l.key, leg: l.leg, trip, dir: d.dir }))));
      routes = legs.filter((r) => located(r.leg))
        .map((r) => ({ ...r, gc: gcPath(r.leg.from_lat, r.leg.from_lon, r.leg.to_lat, r.leg.to_lon) }))
        .filter((r) => r.gc.length);
      list.replaceChildren(...legs.filter(({ leg }) => leg.from && leg.to).map(({ leg, trip }) => make("li", null,
        `${trip.name}, ${[leg.flight_no, displayCode(leg.from_iata, leg.from)].filter(Boolean).join(" ")} to ${displayCode(leg.to_iata, leg.to)}${isAirborne(leg) ? ", in the air" : ""}`)));
      drawKey();
      if (focused) { const again = [...keyEl.children].find((b) => b.dataset.trip === focused); if (again) again.focus({ preventScroll: true }); }
      draw();
    },
    tick,
    show() { shown = true; containerEl.hidden = false; draw(); },
    hide() { shown = false; containerEl.hidden = true; },
    destroy() { shown = false; resized.disconnect(); containerEl.replaceChildren(); containerEl.className = ""; },
  };
}
