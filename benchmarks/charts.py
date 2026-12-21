"""Pure-Python SVG chart generator for FastChrome benchmark reports (zero dependencies)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


PALETTE = {
    "Google Chrome (stock)": "#ef4444",
    "Ungoogled Chromium (stock)": "#f59e0b",
    "FastChrome (default)": "#10b981",
    "FastChrome (ultra)": "#06b6d4",
    "FastChrome (strict-iso)": "#8b5cf6",
}


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_memory_chart_svg(results: dict[str, Any], out_path: Path) -> None:
    """Render grouped bar chart of Physical Memory (MB) across 10 -> 100 Tabs."""
    tab_counts: list[int] = results["meta"]["tab_counts"]
    browsers: list[dict[str, Any]] = results["browsers"]

    width = 900
    height = 440
    pad_l, pad_r, pad_t, pad_b = 80, 30, 86, 62
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    max_val = 100.0
    for b in browsers:
        for tc in tab_counts:
            entry = b["tabs"].get(str(tc))
            if entry:
                max_val = max(max_val, float(entry["phys_mb"]))
    step = 1000.0 if max_val > 3000 else 500.0 if max_val > 1200 else 200.0
    y_max = ((int(max_val) // int(step)) + 1) * step

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" rx="12" fill="#070b14"/>',
        '<text x="32" y="34" fill="#f8fafc" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="18" font-weight="800">Physical RAM Footprint: Google Chrome vs. FastChrome (Lower is Better)</text>',
        f'<text x="32" y="54" fill="#94a3b8" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="12">OS kernel physical footprint across full process tree (O(1) tab scaling) · {_esc(results["meta"]["machine"])}</text>',
    ]

    lx = 32
    for b in browsers:
        name = b["name"]
        color = PALETTE.get(name, "#8b5cf6")
        lines.append(f'<rect x="{lx}" y="66" width="11" height="11" rx="2" fill="{color}"/>')
        lines.append(
            f'<text x="{lx + 16}" y="76" fill="#cbd5e1" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="11.5">{_esc(name)}</text>'
        )
        lx += len(name) * 7 + 34

    ticks = 5
    for i in range(ticks + 1):
        val = (y_max / ticks) * i
        y = pad_t + plot_h - (val / y_max) * plot_h
        lines.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{pad_l + plot_w}" y2="{y:.1f}" stroke="#1e293b" stroke-width="1"/>')
        label = f"{val / 1024:.1f} GB" if val >= 1024 else f"{int(val)} MB"
        lines.append(
            f'<text x="{pad_l - 10}" y="{y + 4:.1f}" text-anchor="end" fill="#94a3b8" font-family="-apple-system,sans-serif" font-size="11">{label}</text>'
        )

    group_w = plot_w / max(1, len(tab_counts))
    n_b = max(1, len(browsers))
    bar_gap = 6
    bar_w = min(40, (group_w * 0.78 - bar_gap * (n_b - 1)) / n_b)
    total_bars_w = n_b * bar_w + (n_b - 1) * bar_gap

    for gi, tc in enumerate(tab_counts):
        gx = pad_l + gi * group_w + (group_w - total_bars_w) / 2
        cx = pad_l + gi * group_w + group_w / 2
        lines.append(
            f'<text x="{cx:.1f}" y="{height - 22}" text-anchor="middle" fill="#e2e8f0" font-family="-apple-system,sans-serif" font-size="13" font-weight="700">{tc} Tabs</text>'
        )
        for bi, b in enumerate(browsers):
            entry = b["tabs"].get(str(tc))
            if not entry:
                continue
            val = float(entry["phys_mb"])
            bh = (val / y_max) * plot_h
            bx = gx + bi * (bar_w + bar_gap)
            by = pad_t + plot_h - bh
            color = PALETTE.get(b["name"], "#8b5cf6")
            lines.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{max(3.0, bh):.1f}" rx="4" fill="{color}"/>')
            lines.append(
                f'<text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" fill="#f1f5f9" font-family="-apple-system,sans-serif" font-size="10" font-weight="700">{int(round(val))}</text>'
            )

    lines.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def render_speed_chart_svg(results: dict[str, Any], out_path: Path) -> None:
    """Render side-by-side comparison of Foreground Speed & Process Count at Peak Tabs."""
    browsers: list[dict[str, Any]] = results["browsers"]
    peak_tabs = str(max(results["meta"]["tab_counts"]))
    width = 900
    height = 310
    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" rx="12" fill="#070b14"/>',
        '<text x="32" y="34" fill="#f8fafc" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="18" font-weight="800">Speed &amp; Process Overhead: Google Chrome vs. FastChrome (Lower is Better)</text>',
        f'<text x="32" y="54" fill="#94a3b8" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="12">Identical Chromium 159 milestone · Fresh profiles · Local multi-origin workload ({peak_tabs} tabs peak)</text>',
    ]

    max_speed = max((float(b["speed"]["totalMs"]) for b in browsers), default=500.0) * 1.18
    max_procs = max((float(b["tabs"][peak_tabs]["process_count"]) for b in browsers), default=50.0) * 1.18

    panels = [
        ("DOM + JS + Canvas Workload (ms)", 32, 410, max_speed, lambda b: float(b["speed"]["totalMs"]), "ms"),
        (f"OS Processes Spawned at {peak_tabs} Tabs", 468, 400, max_procs, lambda b: float(b["tabs"][peak_tabs]["process_count"]), "procs"),
    ]

    for title, px, pw, pmax, getter, unit in panels:
        lines.append(
            f'<text x="{px}" y="88" fill="#cbd5e1" font-family="-apple-system,sans-serif" font-size="13" font-weight="700">{_esc(title)}</text>'
        )
        y = 108
        bar_area_w = pw - 190
        for b in browsers:
            name = b["name"]
            val = getter(b)
            bw = max(5.0, (val / max(1.0, pmax)) * bar_area_w)
            color = PALETTE.get(name, "#8b5cf6")
            short_name = name.replace("Ungoogled Chromium", "Chromium").replace("Google Chrome", "Chrome")
            lines.append(
                f'<text x="{px}" y="{y + 18}" fill="#e2e8f0" font-family="-apple-system,sans-serif" font-size="11.5">{_esc(short_name)}</text>'
            )
            bx = px + 132
            lines.append(f'<rect x="{bx}" y="{y + 4}" width="{bw:.1f}" height="20" rx="4" fill="{color}"/>')
            lines.append(
                f'<text x="{bx + bw + 8:.1f}" y="{y + 18}" fill="#f8fafc" font-family="-apple-system,sans-serif" font-size="11.5" font-weight="700">{val:.0f} {unit}</text>'
            )
            y += 44

    lines.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
