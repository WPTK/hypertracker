#!/usr/bin/env python3
"""WCAG contrast check for the color pairs in app/static/css/theme.css, in both themes.

Reads the real custom properties (no copies of the values live here), works out each
person's tints the way the stylesheet does, and checks text at 4.5:1 and borders, markers
and route lines at 3:1. Exits 1 if any pair falls short.

    python tools/contrast_check.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "app/static/css/theme.css"
TEXT, UI = 4.5, 3.0
PEOPLE = range(1, 7)
STATUS = ("landed", "delayed", "cancelled", "unverified")


def parse() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Custom properties per theme, and the thinner tints some people get in the dark theme."""
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    themes: dict[str, dict[str, str]] = {"dark": {}, "light": {}}
    thin: dict[str, dict[str, str]] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        props = dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", body))
        sel = sel.strip()
        if sel == ":root":
            themes["dark"].update(props)
            themes["light"].update(props)
        elif sel == ':root[data-theme="light"]':
            themes["light"].update(props)
        elif sel.startswith(":root:not(") and "mix" in props:
            for n in re.findall(r"\.c-(\d)", sel):
                thin[str(int(n) + 1)] = props
    return themes, thin


def rgb(value: str) -> tuple[float, ...]:
    if value.startswith("#"):
        return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))
    return tuple(float(x) for x in re.findall(r"[\d.]+", value))


def mix(a, b, share: float):
    return tuple(x * share + y * (1 - share) for x, y in zip(a, b, strict=True))


def luminance(c) -> float:
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def ratio(a, b) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def pairs(v: dict[str, str], thin: dict[str, dict[str, str]]):
    c = {k: rgb(x) for k, x in v.items() if x.startswith("#")}
    alpha = rgb(v["hover"])
    grounds = {"page": c["page"], "card": c["card"]}
    grounds["hovered card"] = mix(alpha[:3], c["card"], alpha[3])
    for name, g in grounds.items():
        yield f"text-0 on {name}", c["text-0"], g, TEXT
        yield f"line-control on {name}", c["line-control"], g, UI
    for name in ("page", "card"):
        yield f"text-1 on {name}", c["text-1"], grounds[name], TEXT
    yield "danger text on card", c["danger"], c["card"], TEXT
    yield "page on text-0 (primary button, picked chip, note)", c["page"], c["text-0"], TEXT
    for s in STATUS:
        yield f"st-{s} marker on card", c[f"st-{s}"], c["card"], UI
    for n in PEOPLE:
        t, share = c[f"p{n}"], thin.get(str(n), v)
        part = {k: float(share[k].rstrip("%")) / 100 for k in ("mix", "mix2")}
        ground, strip = mix(t, c["card"], part["mix"]), mix(t, c["card"], part["mix2"])
        yield f"p{n}-on on p{n} (name, banner, flight day)", c[f"p{n}-on"], t, TEXT
        yield f"text-0 on p{n} trip ground", c["text-0"], ground, TEXT
        yield f"text-0 on p{n} date strip", c["text-0"], strip, TEXT
        yield f"p{n} line on card", t, c["card"], UI
        for s in STATUS:
            yield f"st-{s} marker on p{n} ground (filtered out)", c[f"st-{s}"], ground, UI


def main() -> int:
    themes, thin = parse()
    failed = 0
    for theme, v in themes.items():
        for label, a, b, need in pairs(v, thin if theme == "dark" else {}):
            r = ratio(a, b)
            failed += r < need
            print(f"{'ok  ' if r >= need else 'FAIL'} {theme:5} {r:6.2f}:1 (needs {need})  {label}")
    print(f"\n{failed} pair(s) below the floor" if failed else "\nall pairs pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
