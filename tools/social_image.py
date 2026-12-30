"""Draws app/static/img/social.png, the picture shown when someone shares the link.

    python tools/social_image.py        (needs Playwright with Chromium)

A 150-foot-wide precision runway, seen from short final. Every marking has the size and place
given in FAA AC 150/5340-1M, chapter 2 and figure A-1, except that the name stands where the
runway number would. Its letters are stretched along the runway, as on real pavement, so they
look right from the approach. All lengths below are in feet from the threshold.
"""

import base64
import pathlib

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "img" / "social.png"
WIDTH, LENGTH = 150, 10000

# The camera: 1200 x 630 picture, horizon at HORIZON, the threshold on the bottom edge.
HORIZON, BACK, NEAR_WIDTH = 170, 300, 1180  # px, feet before the threshold, px
FOCAL = NEAR_WIDTH / WIDTH * BACK
EYE = (630 - HORIZON) * BACK / FOCAL  # feet above the runway
PX = 4  # drawing pixels per foot, before the projection


def bar(left, start, width, length):
    """A white rectangle: left edge from the centerline, near end from the threshold."""
    x, y = (WIDTH / 2 + left) * PX, (LENGTH - start - length) * PX
    return f'<i style="left:{x}px;top:{y}px;width:{width * PX}px;height:{length * PX}px"></i>'


def pair(inner, start, width, length):
    return bar(inner, start, width, length) + bar(-inner - width, start, width, length)


NAME_START, NAME_END = 210, 450  # 40 feet after the threshold stripes, 40 before the centerline
marks = [pair(WIDTH / 2 - 3, 0, 3, LENGTH)]  # runway edges, 3 wide
marks += [pair(5.75 + 11.5 * i, 20, 5.75, 150) for i in range(6)]  # 12 threshold stripes
marks += [bar(-1.5, at, 3, 120) for at in range(NAME_END + 40, LENGTH - 450, 200)]  # centerline
marks += [pair(36, 1020, 30, 150)]  # aiming point
for start, bars in ((520, 3), (1520, 2), (2020, 2), (2520, 1), (3020, 1)):  # touchdown zone
    marks += [pair(36 + 11 * i, start, 6, 75) for i in range(bars)]

# Drawing pixel (a, b) to picture: distance d = BACK + LENGTH - b / PX, then x = 600 + FOCAL * u / d
# and y = HORIZON + FOCAL * EYE / d. As a CSS matrix, by columns:
far = BACK + LENGTH
matrix = [
    [FOCAL / PX, 0, 0, 0],
    [-600 / PX, -HORIZON / PX, 0, -1 / PX],
    [0, 0, 1, 0],
    [600 * far - FOCAL * WIDTH / 2, HORIZON * far + FOCAL * EYE, 0, far],
]
matrix3d = ",".join(f"{n / far:.12f}" for col in matrix for n in col)

PAGE = f"""<!DOCTYPE html><html data-theme="light"><head><base href="http://site/">
<link rel="stylesheet" href="css/theme.css">
<style>
  body {{ margin: 0; width: 1200px; height: 630px; overflow: hidden; position: relative; background: var(--p1); }}
  .sky {{ position: absolute; inset: 0 0 auto; height: {HORIZON}px; background: #f58a3c; overflow: hidden; }}
  .sun {{ position: absolute; left: 480px; top: {HORIZON - 124}px; width: 240px; height: 240px; border-radius: 50%; background: var(--p2); }}
  .runway {{ position: absolute; left: 0; top: 0; width: {WIDTH * PX}px; height: {LENGTH * PX}px; background: #161616;
    transform-origin: 0 0; transform: matrix3d({matrix3d}); }}
  i {{ position: absolute; background: #fff; }}
  b {{ position: absolute; left: 0; top: 0; white-space: nowrap; transform-origin: 0 0; color: #fff; font: 700 100px/1 var(--font); letter-spacing: -0.02em; }}
</style></head><body>
<div class="sky"><div class="sun"></div></div>
<div class="runway">{"".join(marks)}<b>Hypertracker</b></div>
<script type="module">
  await document.fonts.load("700 100px 'Overused Grotesk'");
  /* Fit the inked part of the word to its box: 128 feet wide, from NAME_START to NAME_END. */
  const el = document.querySelector("b"), c = document.createElement("canvas").getContext("2d");
  c.font = "700 100px 'Overused Grotesk'"; c.letterSpacing = "-2px"; c.textBaseline = "alphabetic";
  const m = c.measureText("Hypertracker");
  const base = document.createElement("span");
  base.style.cssText = "display:inline-block;width:0;height:0"; el.append(base);
  const baseline = base.offsetTop, ink = m.actualBoundingBoxLeft + m.actualBoundingBoxRight;
  const top = baseline - m.actualBoundingBoxAscent, tall = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
  const sx = 128 * {PX} / ink, sy = {(NAME_END - NAME_START) * PX} / tall;
  el.style.transform = `translate(${{{(WIDTH / 2 - 64) * PX} + m.actualBoundingBoxLeft * sx}}px, ${{{(LENGTH - NAME_END) * PX} - top * sy}}px) scale(${{sx}}, ${{sy}})`;
  document.body.dataset.ready = "1";
</script></body></html>"""
TYPES = {".css": "text/css", ".woff2": "font/woff2"}


def serve(route):
    path = route.request.url.removeprefix("http://site/")
    if not path:
        route.fulfill(body=PAGE, content_type="text/html")
        return
    file = ROOT / "app" / "static" / path
    route.fulfill(body=file.read_bytes(), content_type=TYPES[file.suffix])


with sync_playwright() as p:
    browser = p.chromium.launch()
    size = {"width": 1200, "height": 630}
    page = browser.new_page(viewport=size, device_scale_factor=4)
    page.route("http://site/**", serve)
    page.goto("http://site/")
    page.wait_for_selector("body[data-ready]")
    OUT.parent.mkdir(exist_ok=True)
    big = base64.b64encode(page.screenshot()).decode()
    # Drawn at four times the size and shrunk, which smooths the slanted edges.
    page = browser.new_page(viewport=size)
    page.set_content(f'<body style="margin:0"><img width="1200" src="data:image/png;base64,{big}">')
    page.screenshot(path=OUT)
    browser.close()
print(OUT, OUT.stat().st_size // 1024, "KB")
