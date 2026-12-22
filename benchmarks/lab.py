#!/usr/bin/env python3
"""Does a Chromium switch make everyday use faster or leaner? Tests groups of switches on top of
FastChrome as it ships.

Every round runs all arms in a new random order. "control" is FastChrome compared with itself: a
real effect has to stand clear of what that arm shows. .github/workflows/lab.yml runs each group on
a machine of its own.

    python3 benchmarks/lab.py startup --rounds 15
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.ablate import diff_interval  # noqa: E402
from benchmarks.browser import CHROMIUM, Browser, fastchrome_command  # noqa: E402
from benchmarks.cdp import CDPError  # noqa: E402
from benchmarks.everyday import Pages  # noqa: E402

ARMS = json.loads((Path(__file__).parent / "arms.json").read_text())
METRICS = ["launch_ms", "newtab_ms", "app_ms", "article_ms", "back_ms", "mem1_mb", "mem5_mb"]
PAINTED = "document.readyState === 'complete' && performance.getEntriesByName('first-contentful-paint').length > 0"


def command(flags: list[str]) -> list[str]:
    assert CHROMIUM is not None
    return [CHROMIUM, *flags[1:]] if flags[:1] == ["chromium"] else fastchrome_command(*flags)


def everyday(flags: list[str], srv: Pages, profile: str, run: str) -> dict[str, float]:
    with Browser(command(flags), srv.url(0, f"/light?{run}"), profile=profile) as b:
        b.until(b.first_page(), PAINTED)
        out = {"launch_ms": b.elapsed_ms()}

        def open_tab(url: str) -> float:
            t = time.perf_counter()
            b.until(b.attach(b.new_tab(url)), PAINTED)
            took = (time.perf_counter() - t) * 1000
            time.sleep(0.4)
            return took

        time.sleep(2.5)
        out["mem1_mb"] = b.memory_mb()
        out["newtab_ms"] = statistics.median(open_tab("chrome://newtab/") for _ in range(3))
        out["app_ms"] = statistics.median(open_tab(srv.url(i, f"/app/{i}?{run}")) for i in range(1, 5))
        tab = b.attach(b.new_tab(srv.url(9, f"/light?{run}")))
        b.until(tab, f"location.pathname === '/light' && {PAINTED}")
        loads, backs = [], []
        for i in range(3):
            page = f"/article?{run}-{i}"
            t = time.perf_counter()
            b.js(tab, f"location.href = {json.dumps(srv.url(9, page))}")
            b.until(tab, f"location.href.endsWith({json.dumps(page)}) && {PAINTED}")
            loads.append((time.perf_counter() - t) * 1000)
            time.sleep(0.4)
        for _ in range(2):
            t = time.perf_counter()
            here = b.js(tab, "location.href")
            b.js(tab, "history.back()")
            b.until(tab, f"location.href !== {json.dumps(here)} && {PAINTED}")
            backs.append((time.perf_counter() - t) * 1000)
            time.sleep(0.4)
        out["article_ms"], out["back_ms"] = statistics.median(loads), statistics.median(backs)
        time.sleep(4)
        out["mem5_mb"] = b.memory_mb()
        return out


def speedometer(flags: list[str], srv: Pages, profile: str, run: str) -> dict[str, float]:
    with Browser(command(flags), profile=profile) as b:
        time.sleep(2)
        tab = b.attach(b.new_tab(srv.url(0, f"/speedometer/index.html?startAutomatically&{run}")))
        return {"speedometer": float(b.until(tab, "document.querySelector('#result-number')?.textContent", 400))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("group", choices=ARMS)
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--speedometer-dir", type=Path, help="measure Speedometer instead of everyday actions")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    arms: dict[str, list[str]] = {"shipped": [], "control": [], **ARMS[args.group]}
    srv = Pages()
    srv.speedometer = args.speedometer_dir.resolve() if args.speedometer_dir else None
    measure = speedometer if args.speedometer_dir else everyday
    metrics = ["speedometer"] if args.speedometer_dir else METRICS
    data: dict[str, dict[str, list[float]]] = {a: {m: [] for m in metrics} for a in arms}
    base = Path(tempfile.mkdtemp(prefix="fastchrome-run-lab-"))
    try:
        for i, flags in enumerate(arms.values()):  # everyday launches are not first launches
            (base / str(i)).mkdir()
            with Browser(command(flags), srv.url(0, "/light?first"), profile=str(base / str(i))):
                time.sleep(8)
        alive = list(enumerate(arms))
        for round_ in range(args.rounds):
            for i, name in random.sample(alive, len(alive)):
                for attempt in range(3):
                    try:
                        got = measure(arms[name], srv, str(base / str(i)), f"{round_}-{i}-{attempt}")
                        break
                    except (AssertionError, CDPError) as e:
                        print(f"{name}: {str(e)[:200]}", flush=True)
                else:
                    print(f"{name} fails every time, dropped", flush=True)
                    alive.remove((i, name))
                    del data[name]
                    continue
                for m in metrics:
                    data[name][m].append(got[m])
    finally:
        shutil.rmtree(base, ignore_errors=True)

    rows = [f"| {args.group} | " + " | ".join(metrics) + " |", "|---|" + "---:|" * len(metrics)]
    for name in data:
        cells = []
        for m in metrics:
            cell = f"{statistics.median(data[name][m]):.0f}" if m != "speedometer" else f"{statistics.median(data[name][m]):.2f}"
            if name != "shipped":
                lo, hi = diff_interval(data["shipped"][m], data[name][m])
                cell += f" [{lo:+.1f}, {hi:+.1f}]" + ("**\\***" if lo > 0 or hi < 0 else "")
            cells.append(cell)
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    table = "\n".join(rows)
    print(table)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as f:
            f.write(f"Median, and 95% interval of the difference from FastChrome as shipped. \\* = clear of zero.\n\n{table}\n")
    if args.out:
        args.out.write_text(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
