#!/usr/bin/env python3
"""FastChrome against stock Google Chrome and plain Chromium, on identical local pages.

    cargo build --release
    python3 benchmarks/bench.py            # everything, about half an hour
    python3 benchmarks/bench.py --only speed

How it stays fair:
  * Speed runs are interleaved in random order and reported as a median with its spread. The first
    round is not counted, so no browser pays for a cold disk cache on behalf of the others.
  * "startup" is from starting the program to a finished first page, on a profile that has been used
    before, like an everyday launch. "page" is the same page again once the browser has settled.
  * Memory is the kernel's physical footprint of the whole process tree (macOS phys_footprint,
    Linux PSS), after the browser has had time to settle.
  * FastChrome runs exactly as shipped, through its own launcher, with default settings.

What it does not show: Chrome keeps every tab loaded, FastChrome unloads the ones you are not
using. That is the whole point, and its price is the reload measured under "wake".
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.browser import CHROME, CHROMIUM, REPO_ROOT, Browser, fastchrome_command, wait_for  # noqa: E402
from benchmarks.charts import memory_chart  # noqa: E402
from benchmarks.workload_server import WorkloadServer  # noqa: E402

SETTLE_SEC = 140  # FastChrome keeps up to twelve tabs awake for two minutes
APP_READY = "window.__FASTCHROME_APP_READY === true"


def machine() -> str:
    if platform.system() != "Darwin":
        return f"{platform.system()} {platform.release()} {platform.machine()}"
    product_version = subprocess.check_output(["sw_vers", "-productVersion"], text=True).strip()
    out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string", "hw.memsize"], text=True).split("\n")
    return f"{out[0]}, {int(out[1]) >> 30} GB, macOS {product_version}"


def browsers() -> dict[str, list[str]]:
    found = {"Google Chrome": [CHROME], "Chromium": [CHROMIUM]}
    commands = {name: [str(path[0])] for name, path in found.items() if path[0]}
    commands["FastChrome"] = fastchrome_command()
    commands["FastChrome ultra"] = fastchrome_command("--profile", "ultra")
    return commands


def version(command: list[str]) -> str:
    binary = command[command.index("--binary") + 1] if "--binary" in command else command[0]
    return subprocess.check_output([binary, "--version"], text=True).strip()


def summary(samples: list[float]) -> dict[str, float]:
    low, _, high = statistics.quantiles(samples, n=4)
    return {"median": round(statistics.median(samples), 1), "q1": round(low, 1), "q3": round(high, 1)}


def measure_speed(commands: dict[str, list[str]], srv: WorkloadServer, rounds: int) -> dict[str, Any]:
    startup: dict[str, list[float]] = {name: [] for name in commands}
    page: dict[str, list[float]] = {name: [] for name in commands}
    result = "window.__SPEED_RESULT__"
    with tempfile.TemporaryDirectory(prefix="fastchrome-run-", ignore_cleanup_errors=True) as profiles:
        for i in range(rounds + 1):
            for name in random.sample(list(commands), len(commands)):
                profile = Path(profiles, name.replace(" ", "-"))
                profile.mkdir(exist_ok=True)
                with Browser(commands[name], srv.speed_bench_url(), profile=str(profile)) as b:
                    b.until(b.first_page(), result)
                    launched = b.elapsed_ms()
                    time.sleep(3)
                    loads = [b.until(b.attach(b.new_tab(srv.speed_bench_url())), result)["totalMs"] for _ in range(3)]
                    if i > 0:  # round 0 creates the profiles and warms the disk cache
                        startup[name].append(launched)
                        page[name].append(statistics.median(loads))
    return {name: {"startup_ms": summary(startup[name]), "page_ms": summary(page[name])} for name in commands}


def measure_memory(command: list[str], srv: WorkloadServer, counts: list[int]) -> dict[str, Any]:
    out = {}
    with Browser(command, srv.url_for_tab(1)) as b:
        opened = 1
        for count in counts:
            while opened < count:
                opened += 1
                b.new_tab(srv.url_for_tab(opened))
                time.sleep(0.12)
            time.sleep(SETTLE_SEC)
            out[str(count)] = round(b.memory_mb())
    return out


def measure_wake(srv: WorkloadServer, samples: int) -> dict[str, Any]:
    """Clicking a tab: how long until its page is up, for a sleeping tab and for one still awake."""
    asleep, awake = [], []
    with Browser(fastchrome_command("--hot-tabs", "50", "--idle-sec", "9999"), srv.url_for_tab(1)) as b:
        engine = b.attach(wait_for(
            lambda: next((t["targetId"] for t in b.targets("service_worker") if "/background" in t["url"]
                          and b.js(b.attach(t["targetId"]), "typeof sweepTabs") == "function"), None), "the engine", 20))
        for i in range(2, 4):
            b.until(b.attach(b.new_tab(srv.url_for_tab(i))), APP_READY)
        # Runs inside the engine, where time from the click to the page's own ready flag can be read.
        switch = """(async (path) => {
          const tab = (await chrome.tabs.query({})).find((t) => t.url.endsWith(path));
          const t0 = performance.now();
          await chrome.tabs.update(tab.id, { active: true });
          for (;;) {
            try {
              const [r] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, world: "MAIN",
                func: () => window.__FASTCHROME_APP_READY === true && document.visibilityState === "visible" });
              if (r.result) return performance.now() - t0;
            } catch (_) {}
            await new Promise((r) => setTimeout(r, 2));
          }
        })(%s)"""
        for i in range(samples):
            awake.append(b.js(engine, switch % json.dumps(f"/app/{2 + i % 2}")))
        for _ in range(samples):
            b.js(engine, switch % json.dumps("/app/3"))
            b.js(engine, "sweepTabs(true)")
            asleep.append(b.js(engine, switch % json.dumps("/app/2")))
    return {"asleep_ms": summary(asleep), "awake_ms": summary(awake)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", choices=["speed", "memory", "wake"])
    ap.add_argument("--tabs", default="1,10,25,50,100")
    ap.add_argument("--rounds", type=int, default=15, help="speed runs per browser")
    args = ap.parse_args()

    out_dir = REPO_ROOT / "benchmarks/results"
    path = out_dir / "latest.json"
    results: dict[str, Any] = json.loads(path.read_text()) if args.only and path.is_file() else {}
    commands = browsers()
    results["machine"] = machine()
    results["date"] = date.today().isoformat()
    results["versions"] = {name: version(command) for name, command in commands.items()}

    with WorkloadServer() as srv:
        if args.only in (None, "speed"):
            results["speed"] = measure_speed(commands, srv, args.rounds)
        if args.only in (None, "wake"):
            results["wake"] = measure_wake(srv, 15)
        if args.only in (None, "memory"):
            counts = [int(n) for n in args.tabs.split(",")]
            with ThreadPoolExecutor(2) as pool:  # memory does not depend on how busy the machine is
                order = sorted(commands, key=lambda name: list(commands).index(name) % 2)  # a big one next to a small one
                runs = pool.map(lambda name: measure_memory(commands[name], srv, counts), order)
                found = dict(zip(order, runs))
                results["memory_mb"] = {name: found[name] for name in commands}

    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=2) + "\n")
    if "memory_mb" in results:
        (out_dir / "memory_benchmark.svg").write_text(memory_chart(results))
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
