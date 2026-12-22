#!/usr/bin/env python3
"""Loads real websites in stock Google Chrome and in FastChrome.

    python3 benchmarks/live_bench.py --rounds 7

The two browsers take turns and every round starts from an empty cache. The network and the sites
themselves change from minute to minute, so read the spread and not only the median. FastChrome's
advantage here is its tracker blocker: on a page without trackers there is nothing to gain.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.bench import machine, summary  # noqa: E402
from benchmarks.browser import CHROME, REPO_ROOT, Browser, fastchrome_command  # noqa: E402

SITES = {
    "The Verge": "https://www.theverge.com/",
    "Wikipedia": "https://en.wikipedia.org/wiki/Web_browser",
    "MDN": "https://developer.mozilla.org/en-US/docs/Web/JavaScript",
    "Hacker News": "https://news.ycombinator.com/",
}
TIMEOUT_SEC = 25
TIMING = """(() => {
  const nav = performance.getEntriesByType('navigation')[0];
  if (document.readyState !== 'complete' || !nav || !nav.loadEventEnd || !location.href.startsWith('http')) return null;
  return { interactive_ms: nav.domInteractive, load_ms: nav.loadEventEnd,
           requests: performance.getEntriesByType('resource').length };
})()"""


def visit(command: list[str]) -> tuple[dict[str, dict[str, float]], float]:
    pages = {}
    with Browser(command) as b:
        time.sleep(1.5)
        for name, url in SITES.items():
            page = b.attach(b.new_tab(url))
            try:
                pages[name] = b.until(page, TIMING, TIMEOUT_SEC)
            except (AssertionError, TimeoutError):
                # Never finished, or so busy that it stopped answering. Count it as the limit.
                pages[name] = {"load_ms": TIMEOUT_SEC * 1000.0}
        time.sleep(3)
        return pages, b.memory_mb()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=7)
    args = ap.parse_args()
    commands = {"Google Chrome": [str(CHROME)], "FastChrome": fastchrome_command()}
    runs: dict[str, list[tuple[dict[str, dict[str, float]], float]]] = {name: [] for name in commands}
    for _ in range(args.rounds):
        for name in random.sample(list(commands), len(commands)):
            runs[name].append(visit(commands[name]))

    def column(name: str, site: str, metric: str) -> dict[str, float] | None:
        values = [pages[site][metric] for pages, _ in runs[name] if metric in pages[site]]
        return summary(values) if len(values) > 1 else None

    results: dict[str, Any] = {
        "machine": machine(), "date": date.today().isoformat(), "rounds": args.rounds,
        "sites": {site: {name: {m: column(name, site, m) for m in ("interactive_ms", "load_ms", "requests")}
                         for name in commands} for site in SITES},
        "memory_mb": {name: summary([mb for _, mb in runs[name]]) for name in commands},
    }
    (REPO_ROOT / "benchmarks/results/live_web.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
