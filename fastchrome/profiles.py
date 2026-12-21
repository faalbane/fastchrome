"""FastChrome profiles, binary-verified Chromium 159 speed/memory flags, preferences, and discovery."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sqlite3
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
    disk_cache_mb: int
    media_cache_mb: int
    disable_bfcache: bool
    enable_turbo_blocker: bool = True
    strict_site_isolation: bool = True


PROFILES: dict[str, FastChromeProfile] = {
    "max": FastChromeProfile(
        name="max",
        description="Default FastChrome: maximum SkiaGraphite speed AND maximum O(1) memory efficiency out of the box.",
        renderer_process_limit=4,
        hot_tab_limit=4,
        idle_discard_seconds=30,
        ram_budget_mb=768,
        disk_cache_mb=128,
        media_cache_mb=32,
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
    "turbo": FastChromeProfile(
        name="turbo",
        description="Alias for balanced-fast mode: SkiaGraphite Metal speed + 5 hot tabs.",
        renderer_process_limit=5,
        hot_tab_limit=5,
        idle_discard_seconds=90,
        ram_budget_mb=1024,
        disk_cache_mb=128,
        media_cache_mb=32,
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
    "ultra": FastChromeProfile(
        name="ultra",
        description="Extreme RAM cap (2-3 hot tabs) with full unthrottled foreground GPU/JIT speed.",
        renderer_process_limit=3,
        hot_tab_limit=3,
        idle_discard_seconds=15,
        ram_budget_mb=512,
        disk_cache_mb=64,
        media_cache_mb=16,
        disable_bfcache=True,
        enable_turbo_blocker=True,
    ),
}


# Every feature below is verified present in the Chromium 159 binary (zero dead/placebo flags)
DISABLED_FEATURES_BASE = [
    # Eliminate idle spare renderer process sitting in RAM (~50-90 MB saved immediately)
    "SpareRendererForSitePerProcess",
    # Stop speculative background prerendering & prefetching
    "Prerender2",
    "NoStatePrefetch",
    "SpeculationRulesPrefetch",
    # Strip Google Optimization Hints, Cast/MediaRouter mDNS polling, autofill/metrics servers
    "OptimizationHints",
    "MediaRouter",
    "DialMediaRouteProvider",
    "GlobalMediaControls",
    "AutofillServerCommunication",
    "MetricsReporting",
]

ENABLED_FEATURES_BASE = [
    # Native next-gen GPU backend (Apple Metal Skia Graphite) + direct display compositor + loading boost
    "SkiaGraphite",
    "EnableDrDc",
    "BoostRenderProcessForLoading",
    # Bare-metal networking, Early Hints (HTTP 103), parallel decoding & smart cache hits
    "PreconnectToSearch",
    "EnableEarlyHints",
    "HttpCacheNoVarySearch",
    "ThreadedBodyLoader",
    "RendererSideContentDecoding",
    "ParallelDownloading",
    "ZstdContentEncoding",
    "AsyncDns",
    "WebAssemblyTiering",
    # Deep Chromium 159 memory & GPU reclamation (zero foreground speed regression in ablation)
    "Canvas2DHibernation",
    "PartitionAllocMemoryReclaimer",
    "PartitionAllocEventuallyZeroFreedMemory",
    "MemoryPurgeInBackground",
    "V8FlushCodeBasedOnTabVisibility",
    "V8FlushBytecode",
    "V8MemoryReducer",
    "CompressParkableStrings",
    "ReleaseResourceDecodedDataOnMemoryPressure",
    "UrgentPageDiscarding",
    # Aggressive background JS timer throttling (protects foreground CPU & battery)
    "IntensiveWakeUpThrottling",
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
    extension_dirs: list[str] | None = None,
    enable_extension_cdp: bool = True,
    extra_flags: list[str] | None = None,
) -> list[str]:
    """Assemble the empirically verified FastChrome Chromium flag vector.

    NOTE: Legacy GPU flags (--use-angle=metal, --enable-oop-rasterization, --enable-zero-copy)
    and --js-flags=--max-old-space-size were intentionally removed after ablation benchmarks
    proved they conflicted with Chromium 159's SkiaGraphite Metal pipeline and regressed
    both cold startup (+179-323 ms) and Canvas/DOM speed (up to 3.3x slower).
    """
    disabled = list(DISABLED_FEATURES_BASE)
    if profile.disable_bfcache:
        disabled.append("BackForwardCache")

    enabled = list(ENABLED_FEATURES_BASE)

    flags = [
        f"--user-data-dir={user_data_dir}",
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        # Strip Google/background bloat for fast startup & lower baseline RAM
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
        # Bounded process pool prevents OOM crashes at 50-500+ tabs
        f"--renderer-process-limit={profile.renderer_process_limit}",
        # Capped caches & immediate memory discard
        f"--disk-cache-size={profile.disk_cache_mb * 1024 * 1024}",
        f"--media-cache-size={profile.media_cache_mb * 1024 * 1024}",
        "--aggressive-cache-discard",
        # Modern HTTP/3 QUIC transport
        "--enable-quic",
        f"--disable-features={','.join(disabled)}",
        f"--enable-features={','.join(enabled)}",
    ]

    if not profile.strict_site_isolation:
        flags.append("--process-per-site")

    if enable_extension_cdp:
        flags.append("--enable-unsafe-extension-debugging")

    loaded_exts: list[str] = []
    if extension_dirs:
        loaded_exts.extend(d for d in extension_dirs if d and os.path.isdir(d))
    elif extension_dir and os.path.isdir(extension_dir):
        loaded_exts.append(extension_dir)
    if loaded_exts:
        flags.append(f"--load-extension={','.join(loaded_exts)}")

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

    # Keep lightweight DNS prefetch + TLS preconnect ON for faster link/new-tab loads
    # (heavy RAM-eating Prerender2 / NoStatePrefetch remain disabled via --disable-features)
    prefs.setdefault("net", {})["network_prediction_options"] = 0
    prefs.setdefault("background_mode", {})["enabled"] = False
    perf = prefs.setdefault("performance_tuning", {})
    high_eff = perf.setdefault("high_efficiency_mode", {})
    high_eff["state"] = 2
    high_eff["time_before_discard_in_minutes"] = max(1, profile.idle_discard_seconds // 60)
    prefs.setdefault("browser", {})["enable_spellchecking"] = False
    prefs.setdefault("signin", {})["allowed_on_next_startup"] = False
    prefs.setdefault("search", {})["suggest_enabled"] = True

    # Ungoogled Chromium defaults to "No Search" (http://{searchTerms}).
    # Pre-seed Google Search once so the omnibox works like Chrome out of the box,
    # while still allowing users to switch search engines anytime in chrome://settings/search.
    if "default_search_provider_data" not in prefs:
        prefs["default_search_provider_data"] = {
            "template_url_data": {
                "short_name": "Google",
                "keyword": "google.com",
                "url": "https://www.google.com/search?q={searchTerms}",
                "suggestions_url": "https://www.google.com/complete/search?client=chrome&q={searchTerms}",
                "favicon_url": "https://www.google.com/favicon.ico",
                "safe_for_autoreplace": True,
                "prepopulate_id": 1,
                "is_active": 1,
            }
        }
    prefs.setdefault("profile", {})["default_content_setting_values"] = {
        **prefs.get("profile", {}).get("default_content_setting_values", {}),
        "notifications": 2,
    }

    new_prefs_text = json.dumps(prefs, indent=2)
    if not prefs_path.exists() or prefs_path.read_text(encoding="utf-8") != new_prefs_text:
        prefs_path.write_text(new_prefs_text, encoding="utf-8")

    local_state_path = Path(user_data_dir) / "Local State"
    local_state: dict = {}
    if local_state_path.exists():
        try:
            local_state = json.loads(local_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            local_state = {}
    local_state.setdefault("user_experience_metrics", {})["reporting_enabled"] = False
    local_state.setdefault("background_mode", {})["enabled"] = False
    new_ls_text = json.dumps(local_state, indent=2)
    if not local_state_path.exists() or local_state_path.read_text(encoding="utf-8") != new_ls_text:
        local_state_path.write_text(new_ls_text, encoding="utf-8")

    # On macOS, configure Chromium's official user policy for dev.fastchrome.browser
    # so Google Search works out of the box (overriding Ungoogled Chromium's "No Search")
    # without touching Google Chrome or requiring sudo.
    if platform.system() == "Darwin":
        import subprocess as _sp

        plist_path = Path.home() / "Library" / "Preferences" / "dev.fastchrome.browser.plist"
        if not plist_path.exists() or b"DefaultSearchProviderSearchURL" not in plist_path.read_bytes():
            for args in (
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderEnabled", "-bool", "true"],
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderName", "-string", "Google"],
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderKeyword", "-string", "google.com"],
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderSearchURL", "-string", "https://www.google.com/search?q={searchTerms}"],
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderSuggestURL", "-string", "https://www.google.com/complete/search?client=chrome&q={searchTerms}"],
                ["defaults", "write", "dev.fastchrome.browser", "DefaultSearchProviderIconURL", "-string", "https://www.google.com/favicon.ico"],
            ):
                _sp.run(args, capture_output=True, check=False)
