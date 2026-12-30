/* Throwaway stub of js/map.js: records calls on window.__mapCalls. */
export function createMap(el, opts) {
  window.__mapCalls = [];
  window.__mapOpts = opts;
  el.textContent = "map stub";
  const log = (n, a) => window.__mapCalls.push([n, a]);
  return {
    update: (trips, { tok, hits }) => log("update", { n: trips.length, tok, hits: hits && hits.size }),
    tick: () => log("tick"),
    show: () => { el.hidden = false; log("show"); },
    hide: () => { el.hidden = true; log("hide"); },
    destroy: () => log("destroy"),
  };
}
