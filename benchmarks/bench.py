#!/usr/bin/env python3
"""Head-to-head reproducible benchmark: Google Chrome vs. Ungoogled Chromium vs. FastChrome.

Measures across identical fresh profiles and identical distinct-origin tab workloads:
  - Cold startup latency (process spawn -> CDP ready -> first page load)
  - Foreground DOM + JS + Canvas 2D speed
  - Multi-tab Physical Memory Footprint (`ri_phys_footprint` on macOS / PSS on Linux),
    RSS, and OS process count scaling from 10 up to 100 tabs!
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.charts import render_memory_chart_svg, render_speed_chart_svg  # noqa: E402
from benchmarks.workload_server import WorkloadServer  # noqa: E402
from fastchrome.cdp import CDPClient, list_targets, wait_for_cdp  # noqa: E402
from fastchrome.governor import MemoryGovernor, stage_extension_for_profile  # noqa: E402
from fastchrome.memory import measure_process_tree  # noqa: E402
from fastchrome.profiles import (  # noqa: E402
    PROFILES,
    build_chromium_flags,
    find_chrome_binary,
    find_chromium_binary,
    seed_profile_preferences,
)


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _machine_summary() -> str:
    if platform.system() == "Darwin":
        try:
            cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
            ram_b = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
            os_ver = subprocess.check_output(["sw_vers", "-productVersion"], text=True).strip()
            return f"{cpu} · {ram_b // (1024 ** 3)} GB RAM · macOS {os_ver}"
        except Exception:
            pass
    return f"{platform.machine()} · {platform.system()} {platform.release()}"


def _wait_js_condition(ws_url: str, expr: str, timeout: float = 15.0) -> Any:
    deadline = time.monotonic() + timeout
    with CDPClient(ws_url, timeout=8.0) as client:
        while time.monotonic() < deadline:
            res = client.call(
                "Runtime.evaluate",
                {"expression": expr, "returnByValue": True},
            )
            val = res.get("result", {}).get("value")
            if val:
                return val
            time.sleep(0.1)
    return None


def _sample_tree(pid: int, user_data_dir: str, samples: int = 5, gap_sec: float = 0.4) -> dict[str, Any]:
    phys_list = []
    rss_list = []
    proc_list = []
    last_snap = None
    for idx in range(samples):
        snap = measure_process_tree(pid, user_data_dir=user_data_dir)
        last_snap = snap
        phys_list.append(snap.phys_mb)
        rss_list.append(snap.rss_mb)
        proc_list.append(snap.process_count)
        if idx < samples - 1:
            time.sleep(gap_sec)
    assert last_snap is not None
    return {
        "phys_mb": round(statistics.median(phys_list), 1),
        "rss_mb": round(statistics.median(rss_list), 1),
        "process_count": int(round(statistics.median(proc_list))),
        "renderer_count": last_snap.by_role_count.get("renderer", 0),
        "by_role_mb": {k: round(v / (1024 * 1024), 1) for k, v in sorted(last_snap.by_role_bytes.items())},
    }


def benchmark_candidate(
    name: str,
    binary: str,
    server: WorkloadServer,
    tab_counts: list[int],
    fastchrome_profile_name: str | None = None,
    strict_isolation: bool = False,
    headless: bool = True,
    settle_sec: float = 6.0,
) -> dict[str, Any]:
    """Run startup, foreground speed, and multi-tab memory benchmarks for one browser config."""
    print(f"\n==> Benchmarking: {name}", flush=True)
    version = subprocess.check_output([binary, "--version"], text=True).strip()
    print(f"    Binary: {version}", flush=True)

    tmp_profile = tempfile.mkdtemp(prefix="fastchrome-bench-profile-")
    staged_ext: Path | None = None
    governor: MemoryGovernor | None = None
    proc: subprocess.Popen[bytes] | None = None

    try:
        cdp_port = _pick_free_port()
        extra_flags = ["--window-size=1280,800"]
        if headless:
            extra_flags.append("--headless=new")

        if fastchrome_profile_name is not None:
            from dataclasses import replace
            profile = replace(PROFILES[fastchrome_profile_name], strict_site_isolation=strict_isolation)
            seed_profile_preferences(tmp_profile, profile)
            staged_ext = stage_extension_for_profile(
                REPO_ROOT / "extension",
                profile,
                dest_dir=Path(tmp_profile) / "FastChromeEngine",
            )
            flags = build_chromium_flags(
                profile=profile,
                user_data_dir=tmp_profile,
                cdp_port=cdp_port,
                extension_dir=str(staged_ext),
                enable_extension_cdp=True,
                extra_flags=extra_flags,
            )
        else:
            profile = None
            flags = [
                f"--user-data-dir={tmp_profile}",
                f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1",
                "--no-first-run",
                "--no-default-browser-check",
                *extra_flags,
            ]

        # 1. Cold Startup + First Page Paint
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            [binary, *flags, server.speed_bench_url()],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        ver_info = wait_for_cdp(cdp_port, timeout=20.0)
        browser_ws = ver_info["webSocketDebuggerUrl"]

        speed_result = None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and speed_result is None:
            for t in list_targets(cdp_port):
                if t.get("type") == "page" and "speed-bench" in (t.get("url") or ""):
                    ws_url = t.get("webSocketDebuggerUrl")
                    if ws_url:
                        speed_result = _wait_js_condition(ws_url, "window.__SPEED_RESULT__", timeout=15.0)
                        break
            if speed_result is None:
                time.sleep(0.08)
        startup_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not isinstance(speed_result, dict):
            raise RuntimeError(f"Speed benchmark failed to produce result for {name}")
        print(
            f"    Cold startup + first load: {startup_ms:.0f} ms | "
            f"Speed workload: {speed_result['totalMs']} ms "
            f"(DOM {speed_result['domMs']}ms, JS {speed_result['jsMs']}ms, Canvas {speed_result['canvasMs']}ms)",
            flush=True,
        )

        # Attach FastChrome Memory Governor
        if profile is not None:
            governor = MemoryGovernor(
                root_pid=proc.pid,
                cdp_port=cdp_port,
                user_data_dir=tmp_profile,
                profile=profile,
                poll_interval_sec=2.0,
                quiet=True,
                extension_dir=str(staged_ext) if staged_ext else None,
            )
            governor.attach_and_bootstrap(timeout=10.0)
            print(f"    FastChrome MV3 Turbo Engine loaded: {governor.stats.extension_loaded}", flush=True)

        # 2. Multi-Tab Memory Escalation (cumulative across tab_counts up to 100+)
        opened_tabs = 0
        tab_results: dict[str, Any] = {}

        with CDPClient(browser_ws, timeout=15.0) as b_cdp:
            for target_count in sorted(tab_counts):
                to_open = target_count - opened_tabs
                for _ in range(to_open):
                    opened_tabs += 1
                    url = server.url_for_tab(opened_tabs)
                    b_cdp.call("Target.createTarget", {"url": url})
                    time.sleep(0.12)

                # Wait for latest opened batch to finish rendering its SPA payload
                time.sleep(3.5)

                if governor is not None:
                    governor.run_single_sweep(force_aggressive=True)
                    time.sleep(settle_sec)
                    governor.run_single_sweep(force_aggressive=True)
                else:
                    time.sleep(settle_sec)

                sample = _sample_tree(proc.pid, tmp_profile, samples=5, gap_sec=0.4)
                tab_results[str(target_count)] = sample
                print(
                    f"    [{target_count:3d} tabs] Phys: {sample['phys_mb']:6.1f} MB | "
                    f"RSS: {sample['rss_mb']:6.1f} MB | Procs: {sample['process_count']:3d} "
                    f"(renderers: {sample['renderer_count']:3d})",
                    flush=True,
                )

        return {
            "name": name,
            "version": version,
            "profile": fastchrome_profile_name or "stock",
            "startup_ms": startup_ms,
            "speed": speed_result,
            "tabs": tab_results,
            "extension_loaded": governor.stats.extension_loaded if governor else False,
        }
    finally:
        if governor is not None:
            governor.stop()
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)
        shutil.rmtree(tmp_profile, ignore_errors=True)
        if staged_ext and staged_ext.exists():
            shutil.rmtree(staged_ext, ignore_errors=True)


def print_summary_table(results: dict[str, Any]) -> None:
    tab_counts = results["meta"]["tab_counts"]
    browsers = results["browsers"]
    chrome = next((b for b in browsers if "Google Chrome" in b["name"]), browsers[0])

    print("\n" + "=" * 108)
    print(f"⚡ FASTCHROME BENCHMARK RESULTS  ({results['meta']['machine']})")
    print("=" * 108)
    header = f"{'Browser':<28} {'Speed':>9} " + " ".join(f"{str(tc)+' Tabs':>15}" for tc in tab_counts)
    print(header)
    print("-" * 108)
    for b in browsers:
        cols = []
        for tc in tab_counts:
            mb = b["tabs"][str(tc)]["phys_mb"]
            base_mb = chrome["tabs"][str(tc)]["phys_mb"]
            if b is chrome:
                cols.append(f"{mb:6.0f} MB      ")
            else:
                pct = ((mb - base_mb) / max(1.0, base_mb)) * 100.0
                cols.append(f"{mb:5.0f} ({pct:+.0f}%)")
        print(
            f"{b['name']:<28} {b['speed']['totalMs']:>6.0f} ms "
            + " ".join(f"{c:>15}" for c in cols)
        )
    print("=" * 108)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark FastChrome vs. stock Google Chrome.")
    parser.add_argument("--tabs", default="10,25,50,100", help="Comma-separated tab counts (default: 10,25,50,100)")
    parser.add_argument("--settle", type=float, default=6.0, help="Settle seconds per tab tier")
    parser.add_argument("--windowed", action="store_true", help="Run with visible browser windows instead of headless=new")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "benchmarks" / "results"))
    args = parser.parse_args()

    tab_counts = [int(x.strip()) for x in args.tabs.split(",") if x.strip()]
    chrome_bin = find_chrome_binary()
    chromium_bin = find_chromium_binary()
    headless = not args.windowed

    candidates = [
        ("Google Chrome (stock)", chrome_bin, None, False),
        ("Ungoogled Chromium (stock)", chromium_bin, None, False),
        ("FastChrome (default)", chromium_bin, "max", False),
        ("FastChrome (ultra)", chromium_bin, "ultra", False),
        ("FastChrome (strict-iso)", chromium_bin, "max", True),
    ]

    with WorkloadServer() as server:
        print(f"Local multi-origin workload server running on port {server.port} (headless={headless})", flush=True)
        rows = []
        for name, binary, profile_name, strict_iso in candidates:
            row = benchmark_candidate(
                name=name,
                binary=binary,
                server=server,
                tab_counts=tab_counts,
                fastchrome_profile_name=profile_name,
                strict_isolation=strict_iso,
                headless=headless,
                settle_sec=args.settle,
            )
            rows.append(row)
            time.sleep(2.0)

    results = {
        "meta": {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "machine": _machine_summary(),
            "tab_counts": tab_counts,
            "headless": headless,
            "settle_sec": args.settle,
            "memory_metric": "macOS ri_phys_footprint (proc_pid_rusage)" if platform.system() == "Darwin" else "Linux smaps_rollup PSS",
        },
        "browsers": rows,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "latest.json"
    json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    render_memory_chart_svg(results, out_dir / "memory_benchmark.svg")
    render_speed_chart_svg(results, out_dir / "speed_benchmark.svg")
    print_summary_table(results)
    print(f"\nSaved JSON & SVG charts to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
