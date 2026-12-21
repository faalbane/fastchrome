"""FastChrome profiles, Chromium speed/memory flags, preferences seeding, and binary discovery."""

from __future__ import annotations

import json
import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FastChromeProfile:
    name: str
    description: str
    renderer_process_limit: int
    hot_tab_limit: int
    idle_discard_seconds: int
    ram_budget_mb: int
    v8_max_old_space_mb: int
    disk_cache_mb: int
    media_cache_mb: int
    low_end_device_mode: bool
    v8_optimize_for_size: bool
    disable_bfcache: bool
    enable_turbo_blocker: bool = True
    strict_site_isolation: bool = False


PROFILES: dict[str, FastChromeProfile] = {
    "turbo": FastChromeProfile(
        name="turbo",
        description="Default FastChrome mode: max Metal/GPU + V8 JIT speed with O(1) infinite-tab RAM cap.",
        renderer_process_limit=5,
        hot_tab_limit=5,
        idle_discard_seconds=90,
        ram_budget_mb=1024,
        v8_max_old_space_mb=512,
        disk_cache_mb=128,
        media_cache_mb=32,
        low_end_device_mode=False,
        v8_optimize_for_size=False,
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
    "ultra": FastChromeProfile(
        name="ultra",
        description="Extreme RAM compression for 100+ tab hoarders and 8 GB laptops (sub-300 MB steady state).",
        renderer_process_limit=3,
        hot_tab_limit=3,
        idle_discard_seconds=20,
        ram_budget_mb=512,
        v8_max_old_space_mb=256,
        disk_cache_mb=64,
        media_cache_mb=16,
        low_end_device_mode=True,
        v8_optimize_for_size=False,  # Keep full V8 JIT speed even in ultra RAM mode!
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
    "ludicrous": FastChromeProfile(
        name="ludicrous",
        description="Unrestricted foreground throughput with higher hot-tab pool and zero Google/tracker overhead.",
        renderer_process_limit=8,
        hot_tab_limit=8,
        idle_discard_seconds=180,
        ram_budget_mb=2048,
        v8_max_old_space_mb=768,
        disk_cache_mb=256,
        media_cache_mb=64,
        low_end_device_mode=False,
        v8_optimize_for_size=False,
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
}


DISABLED_FEATURES_BASE = [
    # Eliminate idle spare renderer sitting in RAM (~50-90 MB savings)
    "SpareRendererForSitePerProcess",
    # Stop speculative background prerendering & prefetching
    "Prerender2",
    "PrefetchPrivacyChanges",
    # Strip Google on-device ML / Optimization Guide model downloads
    "OptimizationGuideModelDownloading",
    "OptimizationHintsFetching",
    "OptimizationTargetPrediction",
    "OptimizationHints",
    "OptimizationGuideOnDeviceModel",
    # Strip Cast / Media Router background mDNS discovery & polling
    "MediaRouter",
    "DialMediaRouteProvider",
    "GlobalMediaControls",
    # Strip telemetry, feeds, translate & autofill server pings
    "InterestFeedContentSuggestions",
    "AutofillServerCommunication",
    "Translate",
    "MetricsReporting",
]

ENABLED_FEATURES_BASE = [
    # Aggressive PartitionAlloc reclamation & native Chromium tab discarding
    "PartitionAllocMemoryReclaimer",
    "UrgentPageDiscarding",
    "ProactiveTabFreezeAndDiscard",
    "MemorySaverModeAggressiveness",
    "FreezeWhileKeepActive",
    # Aggressive background JS timer throttling (protects foreground CPU & battery)
    "IntensiveWakeUpThrottling",
    "QuickIntensiveTimerThrottlingAfterLoading",
    # Networking & download acceleration
    "EnableParallelDownloading",
    "UseDnsHttpsSvcbAlpn",
    "AsyncDns",
    # V8 / WebAssembly speed
    "WebAssemblyTiering",
]


def find_chromium_binary(explicit: str | None = None) -> str:
    """Locate open-source Chromium / Ungoogled Chromium binary."""
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        raise FileNotFoundError(f"Configured Chromium binary not found: {explicit}")

    env_bin = os.environ.get("FASTCHROME_CHROMIUM_BIN")
    if env_bin and os.path.isfile(env_bin):
        return env_bin

    candidates: list[str] = []
    if platform.system() == "Darwin":
        candidates.extend([
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            os.path.expanduser("~/Applications/Chromium.app/Contents/MacOS/Chromium"),
            "/Applications/Ungoogled Chromium.app/Contents/MacOS/Chromium",
        ])
    else:
        for name in ("ungoogled-chromium", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    for path in candidates:
        if os.path.isfile(path):
            return path

    raise FileNotFoundError(
        "Could not find open-source Chromium / Ungoogled Chromium. "
        "On macOS install via: brew install --cask ungoogled-chromium"
    )


def find_chrome_binary(explicit: str | None = None) -> str:
    """Locate stock Google Chrome binary for head-to-head benchmarking."""
    if explicit and os.path.isfile(explicit):
        return explicit
    if platform.system() == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    else:
        candidates = [
            p for p in (shutil.which("google-chrome"), shutil.which("google-chrome-stable")) if p
        ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError("Could not locate stock Google Chrome for benchmarking.")


def build_chromium_flags(
    profile: FastChromeProfile,
    user_data_dir: str,
    cdp_port: int,
    extension_dir: str | None = None,
    enable_extension_cdp: bool = True,
    extra_flags: list[str] | None = None,
) -> list[str]:
    """Assemble the complete FastChrome speed + memory Chromium flag vector."""
    disabled = list(DISABLED_FEATURES_BASE)
    if profile.disable_bfcache:
        disabled.append("BackForwardCache")

    enabled = list(ENABLED_FEATURES_BASE)

    js_flags = [f"--max-old-space-size={profile.v8_max_old_space_mb}"]
    if profile.v8_optimize_for_size:
        js_flags.append("--optimize-for-size")

    flags = [
        f"--user-data-dir={user_data_dir}",
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        # Strip Google/background bloat for instant startup and lower baseline RAM
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-domain-reliability",
        "--disable-sync",
        "--disable-breakpad",
        "--disable-client-side-phishing-detection",
        "--disable-default-apps",
        "--disable-hang-monitor",
        "--metrics-recording-only",
        "--no-pings",
        # Bounded process pool prevents OOM crashes when opening 50-500+ tabs
        f"--renderer-process-limit={profile.renderer_process_limit}",
        # Capped caches & immediate memory discard
        f"--disk-cache-size={profile.disk_cache_mb * 1024 * 1024}",
        f"--media-cache-size={profile.media_cache_mb * 1024 * 1024}",
        "--aggressive-cache-discard",
        # V8 heap ceiling (without crippling TurboFan/Maglev JIT)
        f"--js-flags={' '.join(js_flags)}",
        # Hardware-accelerated GPU / zero-copy / OOP rasterization pipeline
        "--ignore-gpu-blocklist",
        "--enable-gpu-rasterization",
        "--enable-zero-copy",
        "--enable-oop-rasterization",
        "--enable-accelerated-2d-canvas",
        "--enable-accelerated-video-decode",
        # Modern HTTP/3 QUIC transport
        "--enable-quic",
        f"--disable-features={','.join(disabled)}",
        f"--enable-features={','.join(enabled)}",
    ]

    if platform.system() == "Darwin":
        flags.append("--use-angle=metal")

    if not profile.strict_site_isolation:
        flags.append("--process-per-site")

    if profile.low_end_device_mode:
        flags.append("--enable-low-end-device-mode")

    if enable_extension_cdp:
        flags.append("--enable-unsafe-extension-debugging")

    if extension_dir and os.path.isdir(extension_dir):
        flags.append(f"--load-extension={extension_dir}")

    if extra_flags:
        flags.extend(extra_flags)

    return flags


def seed_profile_preferences(user_data_dir: str, profile: FastChromeProfile) -> None:
    """Write speed- and memory-hardened Chromium Default/Preferences before startup."""
    default_dir = Path(user_data_dir) / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"

    prefs: dict = {}
    if prefs_path.exists():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prefs = {}

    prefs.setdefault("net", {})["network_prediction_options"] = 2
    prefs.setdefault("background_mode", {})["enabled"] = False
    perf = prefs.setdefault("performance_tuning", {})
    high_eff = perf.setdefault("high_efficiency_mode", {})
    high_eff["state"] = 2
    high_eff["time_before_discard_in_minutes"] = max(1, profile.idle_discard_seconds // 60)
    prefs.setdefault("browser", {})["enable_spellchecking"] = False
    prefs.setdefault("signin", {})["allowed_on_next_startup"] = False
    prefs.setdefault("search", {})["suggest_enabled"] = False
    prefs.setdefault("profile", {})["default_content_setting_values"] = {
        **prefs.get("profile", {}).get("default_content_setting_values", {}),
        "notifications": 2,
    }

    prefs_path.write_text(json.dumps(prefs, indent=2), encoding="utf-8")

    local_state_path = Path(user_data_dir) / "Local State"
    local_state: dict = {}
    if local_state_path.exists():
        try:
            local_state = json.loads(local_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            local_state = {}
    local_state.setdefault("user_experience_metrics", {})["reporting_enabled"] = False
    local_state.setdefault("background_mode", {})["enabled"] = False
    local_state_path.write_text(json.dumps(local_state, indent=2), encoding="utf-8")
