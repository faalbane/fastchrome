"""Draws the memory chart in the README as a static SVG, with no dependencies."""

from __future__ import annotations

from typing import Any

WIDTH, HEIGHT = 860, 420
LEFT, RIGHT, TOP, BOTTOM = 72, 170, 84, 52
SURFACE, INK, MUTED, GRID = "#191919", "#efefef", "#9c9c9c", "#303030"
# Blue and orange from a palette checked for colour-blind readers on this surface.
SERIES = {"Google Chrome": "#338ced", "FastChrome": "#e76624"}


def _nice_step(top: float) -> int:
    return next(s for s in (100, 200, 500, 1000, 2000, 5000) if top / s <= 5)


def memory_chart(results: dict[str, Any]) -> str:
    data = {name: {int(n): mb for n, mb in results["memory_mb"][name].items()}
            for name in SERIES if name in results["memory_mb"]}
    tabs = sorted(next(iter(data.values())))
    top = max(mb for line in data.values() for mb in line.values())
    step = _nice_step(top)
    limit = (int(top) // step + 1) * step

    def x(n: float) -> float:
        return LEFT + n / tabs[-1] * (WIDTH - LEFT - RIGHT)

    def y(mb: float) -> float:
        return HEIGHT - BOTTOM - mb / limit * (HEIGHT - TOP - BOTTOM)

    def text(px: float, py: float, s: str, size: int = 12, fill: str = MUTED, anchor: str = "start", weight: int = 400) -> str:
        return f'<text x="{px:.1f}" y="{py:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">{s}</text>'

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" aria-labelledby="t">',
        '<title id="t">Memory used against number of open tabs: ' + "; ".join(
            f"{name} " + ", ".join(f"{line[n]} MB at {n}" for n in tabs) for name, line in data.items()) + "</title>",
        f'<rect width="{WIDTH}" height="{HEIGHT}" rx="10" fill="{SURFACE}"/>',
        text(24, 34, "Memory used as tabs pile up", 18, INK, weight=600),
        text(24, 56, f"Whole browser, MB. Chrome keeps every tab loaded; FastChrome unloads old ones. {results['machine']}"),
    ]
    for mb in range(0, limit + 1, step):
        parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(mb):.1f}" y2="{y(mb):.1f}" stroke="{GRID}"/>')
        parts.append(text(LEFT - 10, y(mb) + 4, f"{mb:,}", anchor="end"))
    for n in tabs:
        parts.append(text(x(n), HEIGHT - BOTTOM + 22, f"{n} tab{'s' * (n > 1)}", anchor="middle"))
    for name, line in data.items():
        color = SERIES[name]
        points = " ".join(f"{x(n):.1f},{y(line[n]):.1f}" for n in tabs)
        parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
        parts += [f'<circle cx="{x(n):.1f}" cy="{y(line[n]):.1f}" r="5" fill="{color}" stroke="{SURFACE}" stroke-width="2"/>' for n in tabs]
        end_x, end_y = x(tabs[-1]) + 14, y(line[tabs[-1]])
        parts.append(text(end_x, end_y - 2, name, 13, INK, weight=600))
        parts.append(text(end_x, end_y + 15, f"{line[tabs[-1]]:,} MB", 13, INK))
    return "\n".join([*parts, "</svg>"]) + "\n"
