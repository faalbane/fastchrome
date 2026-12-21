"""Fast, non-blocking CDP Memory Governor & OOM Shield for FastChrome.

Monitors OS kernel physical footprint (`ri_phys_footprint` on macOS, PSS on Linux)
and performs fast concurrent sweeps over idle background targets to:
  1. Freeze idle renderer lifecycles (`Page.setWebLifecycleState("frozen")`)
  2. Force V8 GC & purge JS caches (`Memory.forciblyPurgeJavaScriptMemory`)
  3. Trigger Chromium's native memory-pressure reclaimers when exceeding RAM budget
  4. Coordinate with the bundled FastChrome MV3 Tab Hibernator + C++ DNR Blocker
"""

from __future__ import annotations

import concurrent.futures
import json
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cdp import CDPClient, CDPError, list_targets, wait_for_cdp
from .memory import TreeMemorySnapshot, measure_process_tree, measure_process_tree_fast_darwin
from .profiles import FastChromeProfile


@dataclass
class GovernorStats:
    sweeps: int = 0
    tabs_frozen: int = 0
    gc_purges: int = 0
    pressure_signals: int = 0
    last_snapshot: TreeMemorySnapshot | None = None
    extension_loaded: bool = False


def stage_extension_for_profile(
    source_ext_dir: Path,
    profile: FastChromeProfile,
    dest_dir: Path | None = None,
    settings_url: str | None = None,
    stats_url: str | None = None,
) -> Path:
    """Sync MV3 extension into a deterministic persistent path (or temp dir).

    Using a stable path inside `<user_data_dir>/FastChromeEngine` keeps Chromium's
    extension ID constant across restarts (preserving user whitelists & toolbar pin
    state) and avoids recompiling DNR FlatBuffer rules on every cold launch.
    """
    if dest_dir is None:
        stage_dir = Path(tempfile.mkdtemp(prefix=f"fastchrome-ext-{profile.name}-"))
    else:
        stage_dir = dest_dir
        stage_dir.mkdir(parents=True, exist_ok=True)

    for item in source_ext_dir.iterdir():
        dest = stage_dir / item.name
        if item.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            for sub in item.iterdir():
                sub_dest = dest / sub.name
                if sub.is_file() and (
                    (not sub_dest.exists())
                    or sub.stat().st_mtime > sub_dest.stat().st_mtime
                    or sub.stat().st_size != sub_dest.stat().st_size
                ):
                    shutil.copy2(sub, sub_dest)
        elif item.is_file():
            if (not dest.exists()) or item.stat().st_mtime > dest.stat().st_mtime or item.stat().st_size != dest.stat().st_size:
                shutil.copy2(item, dest)

    cfg = {
        "enabled": True,
        "hotTabLimit": profile.hot_tab_limit,
        "idleDiscardSeconds": profile.idle_discard_seconds,
        "ramBudgetMb": profile.ram_budget_mb,
        "turboBlocker": profile.enable_turbo_blocker,
        "skipPinned": True,
        "skipAudible": True,
        "protectUnsavedForms": True,
        "whitelist": [],
        "settingsUrl": settings_url or "",
        "statsUrl": stats_url or "",
    }
    cfg_path = stage_dir / "config.json"
    new_cfg = json.dumps(cfg, indent=2)
    if not cfg_path.exists() or cfg_path.read_text(encoding="utf-8") != new_cfg:
        cfg_path.write_text(new_cfg, encoding="utf-8")
    return stage_dir


class MemoryGovernor:
    """Low-overhead concurrent daemon keeping FastChrome O(1) in RAM at any tab count."""

    def __init__(
        self,
        root_pid: int,
        cdp_port: int,
        user_data_dir: str,
        profile: FastChromeProfile,
        poll_interval_sec: float = 3.0,
        quiet: bool = False,
        extension_dir: str | None = None,
    ) -> None:
        self.root_pid = root_pid
        self.cdp_port = cdp_port
        self.user_data_dir = user_data_dir
        self.profile = profile
        self.poll_interval_sec = poll_interval_sec
        self.quiet = quiet
        self.extension_dir = extension_dir
        self.stats = GovernorStats()

        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._tab_first_seen: dict[str, float] = {}
        self._frozen_targets: set[str] = set()
        self._browser_ws_url: str | None = None

    def attach_and_bootstrap(self, timeout: float = 15.0) -> dict[str, Any]:
        version_info = wait_for_cdp(self.cdp_port, timeout=timeout)
        self._browser_ws_url = version_info.get("webSocketDebuggerUrl")

        if self.extension_dir and self._browser_ws_url:
            targets = list_targets(self.cdp_port)
            already_loaded = any(
                "FastChrome" in (t.get("title") or "")
                or (t.get("url") or "").startswith("chrome-extension://")
                for t in targets
            )
            if already_loaded:
                self.stats.extension_loaded = True
            else:
                try:
                    with CDPClient(self._browser_ws_url, timeout=3.0) as client:
                        client.call("Extensions.loadUnpacked", {"path": self.extension_dir})
                        self.stats.extension_loaded = True
                except CDPError:
                    self.stats.extension_loaded = False
        return version_info

    def _reclaim_single_target(
        self, target: dict[str, Any], over_budget: bool, force_aggressive: bool
    ) -> tuple[str, bool, bool, bool]:
        """Reclaim one idle target with tight non-blocking 0.8s socket timeout."""
        tid = target["id"]
        ws_url = target.get("webSocketDebuggerUrl")
        if not ws_url:
            return tid, False, False, False

        purged = False
        froze = False
        pressured = False
        try:
            with CDPClient(ws_url, timeout=0.8) as page_cdp:
                try:
                    page_cdp.call("Memory.forciblyPurgeJavaScriptMemory")
                    purged = True
                except CDPError:
                    pass
                if tid not in self._frozen_targets:
                    try:
                        page_cdp.call("Page.setWebLifecycleState", {"state": "frozen"})
                        froze = True
                    except CDPError:
                        pass
                if over_budget or force_aggressive:
                    try:
                        page_cdp.call(
                            "Memory.simulatePressureNotification",
                            {"level": "critical" if over_budget else "moderate"},
                        )
                        pressured = True
                    except CDPError:
                        pass
        except Exception:
            # Discarded or closed mid-sweep — ideal outcome, zero wait.
            pass
        return tid, purged, froze, pressured

    def run_single_sweep(self, force_aggressive: bool = False) -> TreeMemorySnapshot:
        """Perform one fast zero-fork memory measurement + reclamation sweep."""
        snap = measure_process_tree_fast_darwin(self.root_pid)
        if snap is None or snap.process_count == 0:
            snap = measure_process_tree(self.root_pid, user_data_dir=self.user_data_dir)
        self.stats.last_snapshot = snap
        self.stats.sweeps += 1

        try:
            targets = list_targets(self.cdp_port)
        except Exception:
            return snap

        page_targets = [
            t
            for t in targets
            if t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")
            and not (t.get("url") or "").startswith(("chrome://", "devtools://", "chrome-extension://"))
        ]

        now = time.monotonic()
        live_ids = {t["id"] for t in page_targets}
        self._frozen_targets.intersection_update(live_ids)
        for tid in list(self._tab_first_seen):
            if tid not in live_ids:
                del self._tab_first_seen[tid]
        for t in page_targets:
            self._tab_first_seen.setdefault(t["id"], now)

        over_budget = snap.phys_mb > self.profile.ram_budget_mb
        hot_limit = max(1, self.profile.hot_tab_limit)

        # Keep frontmost `hot_limit` pages hot when under RAM budget;
        # when OVER RAM budget (e.g. heavy Gmail/YouTube/X tabs), actively purge/GC ALL non-frontmost background tabs!
        cold_candidates = [
            t for t in page_targets[hot_limit:] if force_aggressive or t["id"] not in self._frozen_targets
        ]

        if force_aggressive or over_budget:
            for t in page_targets[1:hot_limit]:
                age = now - self._tab_first_seen.get(t["id"], now)
                if (force_aggressive or over_budget or age >= self.profile.idle_discard_seconds) and t not in cold_candidates:
                    cold_candidates.append(t)

        # Cap concurrent work per sweep so even 200 tabs finishes in <300ms
        batch = cold_candidates[:16]
        if batch:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(batch))) as pool:
                futs = [
                    pool.submit(self._reclaim_single_target, t, over_budget, force_aggressive)
                    for t in batch
                ]
                for fut in concurrent.futures.as_completed(futs, timeout=2.5):
                    try:
                        tid, purged, froze, pressured = fut.result()
                        if purged:
                            self.stats.gc_purges += 1
                        if froze:
                            self._frozen_targets.add(tid)
                            self.stats.tabs_frozen += 1
                        if pressured:
                            self.stats.pressure_signals += 1
                    except Exception:
                        pass

        # Signal browser-wide memory pressure if over budget
        if (over_budget or force_aggressive) and self._browser_ws_url:
            try:
                with CDPClient(self._browser_ws_url, timeout=0.8) as b_cdp:
                    b_cdp.call(
                        "Memory.simulatePressureNotification",
                        {"level": "critical" if over_budget else "moderate"},
                    )
                    self.stats.pressure_signals += 1
            except Exception:
                pass

        return snap

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                snap = self.run_single_sweep(force_aggressive=False)
                if snap.process_count == 0:
                    break
                if not self.quiet:
                    ext_tag = "ext:ON" if self.stats.extension_loaded else "cdp-only"
                    sys.stdout.write(
                        f"\r[FastChrome:{self.profile.name}|{ext_tag}] "
                        f"Phys: {snap.phys_mb:6.1f} MB | RSS: {snap.rss_mb:6.1f} MB | "
                        f"Procs: {snap.process_count:2d} (renderers: {snap.by_role_count.get('renderer', 0):2d}) | "
                        f"Frozen: {len(self._frozen_targets):2d}   "
                    )
                    sys.stdout.flush()
            except Exception:
                pass
            self._stop_evt.wait(self.poll_interval_sec)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="fastchrome-governor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
