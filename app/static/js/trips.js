/* What the board shows, worked out from /api/trips. Pure: no DOM, no state. */
import { clockAt, displayCode, layoverMs, parseUtc, relativeText, revisedAt } from "./format.js";

const DAY = 86400000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dayNo = (iso) => Math.round(Date.parse(iso + "T00:00:00Z") / DAY);
const isoOf = (n) => new Date(n * DAY).toISOString().slice(0, 10);

export const isAirborne = (leg) => leg.live_state === "airborne";
export const depMs = (leg) => parseUtc(leg.dep_utc_est || leg.dep_utc);
export const arrMs = (leg) => parseUtc(leg.arr_utc_est || leg.arr_utc);
/** City, without the suburb some airports carry: "Sydney (Mascot)" reads as "Sydney". */
export const placeOf = (leg, side) =>
  (leg[`${side}_city`] || "").replace(/\s*\(.*\)$/, "") || leg[`${side}_name`] || displayCode(leg[`${side}_iata`], leg[side]);

/** Trips in the order they matter: in the air, then next to leave, then finished. */
export function buildTrips(trips, now, mode, deviceTz) {
  const out = [];
  for (const t of trips) {
    const dirs = [["out", t.out], ["ret", t.ret]].filter(([, legs]) => legs && legs.length).map(([dir, legs]) => ({
      dir,
      legs: legs.map((leg, i) => {
        const dep = clockAt(leg.dep_local, mode, deviceTz);
        return {
          key: `${t.id}-${dir}-${leg.seq}`, leg, dep,
          arr: clockAt(leg.arr_local, mode, deviceTz),
          depNow: revisedAt(leg.dep_local, leg.dep_utc, leg.dep_utc_est, mode, deviceTz),
          arrNow: revisedAt(leg.arr_local, leg.arr_utc, leg.arr_utc_est, mode, deviceTz),
          day: dep ? dep.date : leg.date_local || "",
          prev: legs[i - 1] || null, gap: layoverMs(legs[i - 1], leg), gapNow: layoverMs(legs[i - 1], leg, true),
        };
      }),
    }));
    if (!dirs.length) continue;
    /* A stay between the way out and the way back is not a layover, but a return that leaves
       before the way out lands is a mistake worth showing. */
    if (dirs.length > 1) {
      const prev = dirs[0].legs[dirs[0].legs.length - 1].leg, first = dirs[1].legs[0];
      const gap = layoverMs(prev, first.leg);
      if (gap != null && gap < 0) Object.assign(first, { prev, gap });
    }
    const all = dirs.flatMap((d) => d.legs);
    const days = all.flatMap((l) => [l.day, l.arr && l.arr.date]).filter(Boolean).sort();
    let order = Infinity;
    for (const { leg, day } of all) {
      if (isAirborne(leg)) { order = -Infinity; break; }
      const arr = arrMs(leg);
      if (arr != null && now >= arr) continue;
      order = Math.min(order, depMs(leg) ?? (day ? dayNo(day) * DAY : Infinity));
    }
    out.push({
      id: t.id, owner: t.owner_id, name: t.owner_name || "Someone", color: t.color || 0,
      dirs, legs: all, first: days[0] || "", last: days[days.length - 1] || "", order,
    });
  }
  return out.sort((a, b) => (a.order === b.order ? a.id - b.id : a.order < b.order ? -1 : 1));
}

/** "Austin to Christchurch, home from Auckland", "Perth to London and back", "Denver to Atlanta" */
export function routeText(trip) {
  const [a, b] = trip.dirs;
  const from = placeOf(a.legs[0].leg, "from"), to = placeOf(a.legs[a.legs.length - 1].leg, "to");
  if (!from || !to) return "";
  if (!b || a.dir !== "out") return `${from} to ${to}`;
  const back = placeOf(b.legs[0].leg, "from"), home = placeOf(b.legs[b.legs.length - 1].leg, "to");
  if (!back || home !== from) return `${from} to ${to}`;
  return back === to ? `${from} to ${to} and back` : `${from} to ${to}, home from ${back}`;
}

/** "departs in 2d 4h", "lands in 3h", or "landed 2h ago" once the last flight is down. */
export function whenText(trip, now) {
  const legs = trip.legs.map((l) => l.leg);
  const current = legs.find(isAirborne) || legs.filter((l) => (arrMs(l) ?? 0) > now).sort((a, b) => depMs(a) - depMs(b))[0];
  return relativeText(current || legs[legs.length - 1], now);
}

/** "Jan 1 to 26", "Jan 30 to Feb 2", "Jan 1" */
export function spanText(first, last) {
  if (!first) return "Dates not set";
  const [, m1, d1] = first.split("-").map(Number), [, m2, d2] = last.split("-").map(Number);
  const start = `${MONTHS[m1 - 1]} ${d1}`;
  if (first === last) return start;
  return `${start} to ${m1 === m2 ? d2 : `${MONTHS[m2 - 1]} ${d2}`}`;
}

/**
 * The flights for the banner: {state, flights}. "air" is everyone in the air, soonest to land
 * first. "due" is a flight that should have left and not landed, with no live word on it: live
 * tracking takes a while to see a plane, and never sees some. Otherwise "next" is the flight
 * that leaves next, once per person on it; one without a time counts from the start of its day
 * until the flight after it leaves.
 */
export function nextUp(trips, now) {
  const all = trips.flatMap((trip) => trip.dirs.flatMap((d) => d.legs.map((l, i) => ({ ...l, trip, after: d.legs[i + 1] }))));
  const air = all.filter((l) => isAirborne(l.leg)).sort((a, b) => (arrMs(a.leg) ?? Infinity) - (arrMs(b.leg) ?? Infinity));
  if (air.length) return { state: "air", flights: air };
  const open = all.filter((l) => l.leg.flight_status !== "cancelled" && l.leg.flight_status !== "landed");
  const due = open.filter((l) => depMs(l.leg) <= now && arrMs(l.leg) > now && depMs(l.leg) != null)
    .sort((a, b) => arrMs(a.leg) - arrMs(b.leg));
  if (due.length) return { state: "due", flights: due };
  const from = (l) => depMs(l.leg) ?? (l.day ? dayNo(l.day) * DAY : NaN);
  const until = (l) => depMs(l.leg) ?? (l.after && depMs(l.after.leg)) ?? from(l) + DAY;
  const next = open.filter((l) => until(l) > now).sort((a, b) => from(a) - from(b));
  return { state: "next", flights: next.filter((l) => from(l) === from(next[0])) };
}

/**
 * The months in which someone is away: [{year, month (0-11), weeks: [[day | null, x7]]}].
 * A day is {iso, n, lanes: [{name, color, state}], flyers: [name]}. state is "fly" on a day
 * someone departs, "away" between a trip's first and last day, or "" to hold the lane open
 * so that a person stays on one line through the week.
 */
export function calendarMonths(trips) {
  const people = new Map();
  for (const t of trips) {
    if (!t.first) continue;
    if (!people.has(t.owner)) people.set(t.owner, { name: t.name, color: t.color, days: new Map() });
    const { days } = people.get(t.owner);
    for (let n = dayNo(t.first); n <= dayNo(t.last); n += 1) if (!days.has(isoOf(n))) days.set(isoOf(n), "away");
    for (const l of t.legs) if (l.day) days.set(l.day, "fly");
  }
  const list = [...people.values()];
  const months = [...new Set(list.flatMap((p) => [...p.days.keys()].map((d) => d.slice(0, 7))))].sort();
  return months.map((ym) => {
    const [year, m] = ym.split("-").map(Number);
    const start = dayNo(`${ym}-01`), len = new Date(Date.UTC(year, m, 0)).getUTCDate();
    const lead = new Date(start * DAY).getUTCDay();
    const weeks = [];
    for (let i = 0; i < lead + len; i += 7) {
      const isos = Array.from({ length: 7 }, (_, k) => {
        const n = i + k - lead;
        return n >= 0 && n < len ? isoOf(start + n) : null;
      });
      const here = list.filter((p) => isos.some((d) => d && p.days.has(d)));
      weeks.push(isos.map((iso) => iso && {
        iso, n: Number(iso.slice(8)),
        lanes: here.map((p) => ({ name: p.name, color: p.color, state: p.days.get(iso) || "" })),
        flyers: here.filter((p) => p.days.get(iso) === "fly").map((p) => p.name),
      }));
    }
    return { year, month: m - 1, weeks };
  });
}
