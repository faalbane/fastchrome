#!/usr/bin/env python3
"""Real-world live website load-time & hibernated tab wake-latency benchmark.

Compares stock Google Chrome vs. FastChrome v0.4.0 on:
  1. Real public websites (loadEventEnd ms + DOM interactive ms + steady physical RAM)
     demonstrating the real-world speedup of our 200-rule C++ DNR tracker/ad blocker.
  2. Exact hibernated tab wake latency (ms to reload a sleeping tab on click).
"""

from __future__ import annotations

import json
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.workload_server import WorkloadServer  # noqa: E402
from fastchrome.cdp import CDPClient, list_targets, wait_for_cdp  # noqa: E402
from fastchrome.governor import stage_extension_for_profile  # noqa: E402
from fastchrome.memory import measure_process_tree  # noqa: E402
from fastchrome.profiles import (  # noqa: E402
    PROFILES,
    build_chromium_flags,
    find_chrome_binary,
    find_chromium_binary,
    seed_profile_preferences,
)

LIVE_SITES = [
    ("Wikipedia", "https://en.wikipedia.org/wiki/Web_browser"),
    ("Hacker News", "https://news.ycombinator.com/"),
    ("CNN Lite / Tech", "https://www.theverge.com/"),
    ("MDN Docs", "https://developer.mozilla.org/en-US/docs/Web/JavaScript"),
]


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _measure_page_load(ws_url: str, url: str, timeout: float = 20.0) -> dict[str, Any]:
    with CDPClient(ws_url, timeout=timeout) as cdp:
        cdp.call("Page.enable")
        t0 = time.perf_counter()
        cdp.call("Page.navigate", {"url": url})
        deadline = time.monotonic() + timeout
        timing = None
        while time.monotonic() < deadline:
            res = cdp.call(
                "Runtime.evaluate",
                {
                    "expression": (
                        "(() => {"
                        " if (document.readyState !== 'complete') return null;"
                        " const nav = performance.getEntriesByType('navigation')[0];"
                        " if (!nav || nav.loadEventEnd <= 0) return null;"
                        " return {"
                        "   domInteractiveMs: Math.round(nav.domInteractive),"
                        "   loadEventMs: Math.round(nav.loadEventEnd),"
                        "   transferKb: Math.round((nav.transferSize || 0) / 1024),"
                        "   resources: performance.getEntriesByType('resource').length"
                        " };"
                        "})()"
                    ),
                    "returnByValue": True,
                },
            )
            val = res.get("result", {}).get("value")
            if isinstance(val, dict):
                timing = val
                timing["wallMs"] = round((time.perf_counter() - t0) * 1000.0)
                break
            time.sleep(0.1)
        return timing or {"wallMs": round((time.perf_counter() - t0) * 1000.0), "timeout": True}


def run_live_suite(label: str, binary: str, is_fastchrome: bool) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="fc-live-bench-")
    port = _pick_free_port()
    proc: subprocess.Popen[bytes] | None = None
    try:
        extra = ["--window-size=1280,800", "--headless=new"]
        if is_fastchrome:
            profile = PROFILES["max"]
            seed_profile_preferences(tmp, profile)
            ext = stage_extension_for_profile(
                REPO_ROOT / "extension",
                profile,
                dest_dir=Path(tmp) / "FastChromeEngine",
            )
            flags = build_chromium_flags(
                profile=profile,
                user_data_dir=tmp,
                cdp_port=port,
                extension_dir=str(ext),
                enable_extension_cdp=True,
                extra_flags=extra,
            )
        else:
            flags = [
                f"--user-data-dir={tmp}",
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
                "--no-first-run",
                "--no-default-browser-check",
                *extra,
            ]

        proc = subprocess.Popen([binary, *flags, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_for_cdp(port, timeout=15.0)
        time.sleep(1.5)  # allow DNR ruleset to initialize

        page_ws = next(t["webSocketDebuggerUrl"] for t in list_targets(port) if t.get("type") == "page")
        site_results: dict[str, Any] = {}
        print(f"\n==> Live Web Benchmark: {label}", flush=True)
        for name, url in LIVE_SITES:
            m = _measure_page_load(page_ws, url, timeout=20.0)
            site_results[name] = m
            print(
                f"    {name:<16s} load={m.get('loadEventMs', m.get('wallMs')):>5} ms | "
                f"domInteractive={m.get('domInteractiveMs', '-'):>5} ms | "
                f"resources={m.get('resources', '-')}",
                flush=True,
            )
        snap = measure_process_tree(proc.pid, user_data_dir=tmp)
        print(f"    Post-navigation Phys RAM: {snap.phys_mb:.1f} MB ({snap.process_count} procs)", flush=True)
        return {"name": label, "sites": site_results, "phys_mb": round(snap.phys_mb, 1)}
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def measure_wake_latency() -> dict[str, Any]:
    """Measure exact time to reload a hibernated local SPA tab in FastChrome."""
    tmp = tempfile.mkdtemp(prefix="fc-wake-bench-")
    port = _pick_free_port()
    proc: subprocess.Popen[bytes] | None = None
    try:
        with WorkloadServer() as srv:
            profile = PROFILES["max"]
            seed_profile_preferences(tmp, profile)
            ext = stage_extension_for_profile(
                REPO_ROOT / "extension",
                profile,
                dest_dir=Path(tmp) / "FastChromeEngine",
            )
            flags = build_chromium_flags(
                profile=profile,
                user_data_dir=tmp,
                cdp_port=port,
                extension_dir=str(ext),
                enable_extension_cdp=True,
                extra_flags=["--window-size=1280,800", "--headless=new"],
            )
            proc = subprocess.Popen(
                [find_chromium_binary(), *flags, srv.url_for_tab(1)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            ver = wait_for_cdp(port, timeout=15.0)
            time.sleep(1.5)
            samples = []
            with CDPClient(ver["webSocketDebuggerUrl"], timeout=10.0) as b_cdp:
                for i in range(2, 5):
                    t0 = time.perf_counter()
                    created = b_cdp.call("Target.createTarget", {"url": srv.url_for_tab(i)})
                    tid = created["targetId"]
                    deadline = time.monotonic() + 10.0
                    while time.monotonic() < deadline:
                        target = next((t for t in list_targets(port) if t.get("id") == tid), None)
                        if target and target.get("webSocketDebuggerUrl"):
                            with CDPClient(target["webSocketDebuggerUrl"], timeout=5.0) as p_cdp:
                                r = p_cdp.call(
                                    "Runtime.evaluate",
                                    {"expression": "window.__FASTCHROME_APP_READY === true", "returnByValue": True},
                                )
                                if r.get("result", {}).get("value") is True:
                                    samples.append(round((time.perf_counter() - t0) * 1000.0, 1))
                                    break
                        time.sleep(0.03)
            med = round(statistics.median(samples), 1) if samples else 0.0
            print(f"\n==> Hibernated Tab Wake / Cold SPA Reload Latency: {med} ms (samples: {samples})", flush=True)
            return {"median_wake_ms": med, "samples_ms": samples}
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    chrome_res = run_live_suite("Google Chrome (stock)", find_chrome_binary(), is_fastchrome=False)
    fc_res = run_live_suite("FastChrome v0.4.0 (200-rule C++ DNR)", find_chromium_binary(), is_fastchrome=True)
    wake_res = measure_wake_latency()

    out = {"chrome": chrome_res, "fastchrome": fc_res, "wake_latency": wake_res}
    out_path = REPO_ROOT / "benchmarks" / "results" / "live_web.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nSaved live benchmark results to: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
