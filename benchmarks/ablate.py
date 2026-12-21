#!/usr/bin/env python3
"""Interleaved A/B ablation of Chromium flags: does a flag earn its place?

Every round runs all arms in a freshly shuffled order, and an arm only counts as different from the
baseline when the bootstrap 95% interval of the median difference excludes zero.

    echo '{"plain": [], "bigger cache": ["--disk-cache-size=1000000000"]}' > arms.json
    python3 benchmarks/ablate.py --arms-file arms.json --rounds 8
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.browser import CHROMIUM, Browser  # noqa: E402
from benchmarks.workload_server import WorkloadServer  # noqa: E402

METRICS = ["startup_ms", "dom_ms", "js_ms", "canvas_ms", "newtab_ms", "back_ms", "mem_mb"]


def run_once(command: list[str], srv: WorkloadServer, live_tabs: int) -> dict[str, float]:
    with Browser(command, srv.speed_bench_url()) as b:
        speed = b.until(b.first_page(), "window.__SPEED_RESULT__")
        out = {"startup_ms": b.elapsed_ms(), "dom_ms": speed["domMs"], "js_ms": speed["jsMs"],
               "canvas_ms": speed["canvasMs"]}
        if live_tabs == 0:
            return out

        opened = []
        for i in range(1, live_tabs + 1):
            t = time.perf_counter()
            tab = b.attach(b.new_tab(srv.url_for_tab(i)))
            b.until(tab, "window.__FASTCHROME_APP_READY === true")
            opened.append((time.perf_counter() - t) * 1000)
            time.sleep(0.25)
        out["newtab_ms"] = statistics.median(opened)

        backs = []
        for i in range(3):
            b.js(tab, f"location.href = {json.dumps(srv.url_for_tab(50 + i))}")
            b.until(tab, f"location.pathname === '/app/{50 + i}' && window.__FASTCHROME_APP_READY === true")
            time.sleep(0.3)
            t = time.perf_counter()
            b.js(tab, "history.back()")
            b.until(tab, f"location.pathname === '/app/{live_tabs}' && window.__FASTCHROME_APP_READY === true")
            backs.append((time.perf_counter() - t) * 1000)
            time.sleep(0.2)
        out["back_ms"] = statistics.median(backs)
        time.sleep(2.5)
        out["mem_mb"] = b.memory_mb()
        return out


def diff_interval(a: list[float], b: list[float], draws: int = 4000) -> tuple[float, float]:
    """Bootstrap 95% interval for median(b) - median(a), resampling whole rounds."""
    rng = random.Random(0)
    n = len(a)
    diffs = []
    for _ in range(draws):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(statistics.median(b[i] for i in idx) - statistics.median(a[i] for i in idx))
    diffs.sort()
    return diffs[int(draws * 0.025)], diffs[int(draws * 0.975)]


def compare(arms: dict[str, list[str]], rounds: int, live_tabs: int, binary: str) -> dict[str, dict[str, list[float]]]:
    metrics = METRICS if live_tabs else METRICS[:4]
    data: dict[str, dict[str, list[float]]] = {a: {m: [] for m in metrics} for a in arms}
    with WorkloadServer() as srv:
        run_once([binary], srv, 1)  # warm the disk and shader caches for everyone
        for _ in range(rounds):
            order = list(arms)
            random.shuffle(order)
            for arm in order:
                for metric, val in run_once([binary, *arms[arm]], srv, live_tabs).items():
                    data[arm][metric].append(val)
    return data


def report(data: dict[str, dict[str, list[float]]]) -> None:
    base = next(iter(data))
    print(f"\nbaseline = {base}; * = 95% interval of the difference excludes zero")
    print(f"{'arm':<22}" + "".join(f"{m:>22}" for m in data[base]))
    for arm, metrics in data.items():
        cells = []
        for m in metrics:
            med = statistics.median(metrics[m])
            if arm == base:
                cells.append(f"{med:.1f}")
            else:
                lo, hi = diff_interval(data[base][m], metrics[m])
                cells.append(f"{med:.1f} [{lo:+.1f},{hi:+.1f}]{'*' if lo > 0 or hi < 0 else ' '}")
        print(f"{arm:<22}" + "".join(f"{c:>22}" for c in cells))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arms-file", required=True, help='JSON: {"arm name": ["--flag", ...], ...}; first arm is the baseline')
    ap.add_argument("--rounds", type=int, default=8)
    ap.add_argument("--live-tabs", type=int, default=5, help="0 = startup and page speed only (about 2 s per run)")
    ap.add_argument("--binary", default=CHROMIUM)
    ap.add_argument("--out", help="write raw samples as JSON")
    args = ap.parse_args()
    arms = json.loads(Path(args.arms_file).read_text())
    data = compare(arms, args.rounds, args.live_tabs, args.binary)
    report(data)
    if args.out:
        Path(args.out).write_text(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
