"""FastChrome CLI: launch, install native macOS app, diagnose environment, or run benchmarks."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import socket
import stat
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from .bridge import LocalControlBridge
from .governor import MemoryGovernor, stage_extension_for_profile
from .importer import apply_staged_import, import_from_chrome, scan_all_browser_profiles
from .memory import measure_process_tree, measure_process_tree_fast_darwin
from .profiles import (
    PROFILES,
    build_chromium_flags,
    find_chrome_binary,
    find_chromium_binary,
    seed_profile_preferences,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
EXTENSION_DIR = REPO_ROOT / "extension"
THEME_DIR = REPO_ROOT / "theme"


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def cmd_launch(args: argparse.Namespace) -> int:
    base_profile = PROFILES[args.profile]
    profile = replace(
        base_profile,
        renderer_process_limit=args.renderer_limit or base_profile.renderer_process_limit,
        hot_tab_limit=args.hot_tabs or base_profile.hot_tab_limit,
        idle_discard_seconds=args.idle_sec or base_profile.idle_discard_seconds,
        ram_budget_mb=args.ram_limit or base_profile.ram_budget_mb,
        enable_turbo_blocker=not args.no_blocker,
        strict_site_isolation=not bool(args.consolidate_sites),
    )

    chromium_bin = find_chromium_binary(args.binary)
    if args.profile_dir:
        user_data_dir = os.path.abspath(os.path.expanduser(args.profile_dir))
    else:
        user_data_dir = os.path.expanduser(f"~/.fastchrome/profiles/{profile.name}")
    os.makedirs(user_data_dir, exist_ok=True)
    seed_profile_preferences(user_data_dir, profile)

    user_data_path = Path(user_data_dir)
    relaunch_state: dict[str, Any] = {"staged_import": None, "relaunch": False}
    active_proc: list[subprocess.Popen[bytes] | None] = [None]

    def _trigger_relaunch(staged_dir: Path | None) -> None:
        relaunch_state["staged_import"] = staged_dir
        relaunch_state["relaunch"] = True
        p = active_proc[0]
        if p is not None and p.poll() is None:
            p.terminate()

    def _live_stats() -> dict[str, Any]:
        p = active_proc[0]
        if p is None or p.poll() is not None:
            return {"phys_mb": 0.0, "process_count": 0}
        snap = measure_process_tree_fast_darwin(p.pid)
        if snap is None or snap.process_count == 0:
            snap = measure_process_tree(p.pid, user_data_dir=user_data_dir)
        return {
            "phys_mb": round(snap.phys_mb, 1),
            "rss_mb": round(snap.rss_mb, 1),
            "process_count": snap.process_count,
            "renderers": snap.by_role_count.get("renderer", 0),
        }

    bridge = LocalControlBridge(
        user_data_dir=user_data_path,
        logo_path=REPO_ROOT / "assets" / "fastchrome-logo.png",
        on_request_relaunch=_trigger_relaunch,
        get_live_stats=_live_stats,
    )
    bridge.start()

    staged_ext: Path | None = None
    if not args.no_extension and EXTENSION_DIR.is_dir():
        persistent_ext = user_data_path / "FastChromeEngine"
        staged_ext = stage_extension_for_profile(
            EXTENSION_DIR,
            profile,
            dest_dir=persistent_ext,
            settings_url=bridge.welcome_url,
            stats_url=bridge.stats_url,
        )

    def _shutdown(_sig: int, _frame: object) -> None:
        relaunch_state["staged_import"] = None
        relaunch_state["relaunch"] = False
        p = active_proc[0]
        if p is not None and p.poll() is None:
            p.terminate()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    rc = 0
    first_iteration = True
    try:
        while True:
            relaunch_state["staged_import"] = None
            relaunch_state["relaunch"] = False
            cdp_port = args.cdp_port or _pick_free_port()

            ext_list: list[str] = []
            if staged_ext:
                ext_list.append(str(staged_ext))
            use_flames_theme = (not args.no_theme) and bridge.is_flames_theme_enabled() and THEME_DIR.is_dir()
            if use_flames_theme:
                ext_list.append(str(THEME_DIR))

            flags = build_chromium_flags(
                profile=profile,
                user_data_dir=user_data_dir,
                cdp_port=cdp_port,
                extension_dirs=ext_list,
                enable_extension_cdp=True,
            )

            launch_urls = list(args.urls) if first_iteration else []
            if first_iteration and not launch_urls and not args.no_onboarding and bridge.is_first_run():
                launch_urls = [bridge.welcome_url]
            first_iteration = False

            cmd = [chromium_bin, *flags, *launch_urls]

            if not args.quiet:
                print(f"🔥 Launching FastChrome ({profile.name} profile)")
                print(f"   Engine:          {chromium_bin}")
                print(f"   Profile dir:     {user_data_dir}")
                print(f"   Site Isolation:  {'FULL (per-origin)' if profile.strict_site_isolation else 'Consolidated'}")
                print(f"   Hot tab cap:     {profile.hot_tab_limit} tabs (idle hibernate: {profile.idle_discard_seconds}s)")
                print(f"   RAM shield:      {profile.ram_budget_mb} MB")
                print(f"   Turbo Blocker:   {'ON (80-rule C++ DNR)' if profile.enable_turbo_blocker else 'OFF'}")
                print(f"   Settings UI:     {bridge.welcome_url}")

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            active_proc[0] = proc

            # Pin this background Python governor/bridge strictly to E-cores so Chromium owns 100% of P-cores!
            try:
                os.nice(12)
            except OSError:
                pass
            if platform.system() == "Darwin":
                try:
                    import ctypes as _ct
                    _syslib = _ct.CDLL("/usr/lib/libSystem.B.dylib")
                    # QOS_CLASS_BACKGROUND = 0x09 (Apple Silicon E-cores)
                    _syslib.pthread_set_qos_class_self_np(0x09, 0)
                except Exception:
                    pass

            governor: MemoryGovernor | None = None
            if not args.no_governor:
                governor = MemoryGovernor(
                    root_pid=proc.pid,
                    cdp_port=cdp_port,
                    user_data_dir=user_data_dir,
                    profile=profile,
                    poll_interval_sec=args.poll_sec,
                    quiet=args.quiet,
                    extension_dir=str(staged_ext) if staged_ext else None,
                )
                try:
                    ver = governor.attach_and_bootstrap(timeout=15.0)
                    if not args.quiet:
                        print(f"   Browser:         {ver.get('Browser', 'Chromium')}")
                    governor.start()
                except Exception as exc:
                    print(f"   [warn] Governor could not attach to CDP: {exc}", file=sys.stderr)

            try:
                rc = proc.wait()
            finally:
                if governor:
                    governor.stop()
                active_proc[0] = None

            staged_import = relaunch_state["staged_import"]
            if staged_import is not None and staged_import.is_dir():
                apply_staged_import(staged_import, user_data_path)
            if relaunch_state["relaunch"]:
                continue
            break
    finally:
        bridge.stop()
        if not args.quiet:
            print("\nFastChrome exited cleanly.")
    return rc


def cmd_install_app(args: argparse.Namespace) -> int:
    """Create a true standalone macOS FastChrome.app (single Dock icon, FastChrome menu bar).

    Uses APFS Copy-on-Write (`cp -cR`) to clone Chromium.app at ~0 MB extra disk
    cost, swaps in the flaming FastChrome icon & Info.plist branding, wires the
    bundled Chromium executable through FastChrome's launcher, and ad-hoc signs.
    """
    if platform.system() != "Darwin":
        print("install-app creates a macOS .app bundle. On Linux, run ./bin/fastchrome directly or add to PATH.")
        return 1

    target_dir = Path(os.path.expanduser(args.app_dir))
    if not os.access(target_dir, os.W_OK) and args.app_dir == "/Applications":
        target_dir = Path.home() / "Applications"
    app_path = target_dir / "FastChrome.app"
    chromium_app = Path("/Applications/Chromium.app")
    if not chromium_app.is_dir():
        chromium_app = Path.home() / "Applications" / "Chromium.app"

    python_exec = sys.executable
    cli_bin = REPO_ROOT / "bin" / "fastchrome"
    custom_icns = REPO_ROOT / "assets" / "fastchrome.icns"
    plistbuddy = "/usr/libexec/PlistBuddy"

    def _plist_set(plist_file: Path, key: str, value: str, val_type: str = "string") -> None:
        rc = subprocess.run(
            [plistbuddy, "-c", f"Set :{key} {value}", str(plist_file)],
            capture_output=True,
            check=False,
        ).returncode
        if rc != 0:
            subprocess.run(
                [plistbuddy, "-c", f"Add :{key} {val_type} {value}", str(plist_file)],
                capture_output=True,
                check=False,
            )

    if app_path.exists():
        shutil.rmtree(app_path)

    if chromium_app.is_dir():
        # APFS CoW clone: ~0 MB extra disk, single Dock icon with running dot + FastChrome menu bar!
        rc = subprocess.run(["cp", "-cR", str(chromium_app), str(app_path)], check=False).returncode
        if rc != 0:
            shutil.copytree(chromium_app, app_path, symlinks=True)

        res_dir = app_path / "Contents" / "Resources"
        if custom_icns.is_file():
            shutil.copy2(custom_icns, res_dir / "app.icns")
            # Remove Chromium's compiled Assets.car so macOS renders our flaming app.icns in the Dock!
            assets_car = res_dir / "Assets.car"
            if assets_car.exists():
                assets_car.unlink()

        # Update Info.plist branding & point executable to our FastChromeLauncher via native PlistBuddy
        plist_path = app_path / "Contents" / "Info.plist"
        _plist_set(plist_path, "CFBundleIdentifier", "dev.fastchrome.browser")
        _plist_set(plist_path, "CFBundleName", "FastChrome")
        _plist_set(plist_path, "CFBundleDisplayName", "FastChrome")
        _plist_set(plist_path, "CFBundleExecutable", "FastChromeLauncher")
        _plist_set(plist_path, "CFBundleIconFile", "app.icns")
        subprocess.run(
            [plistbuddy, "-c", "Delete :CFBundleIconName", str(plist_path)],
            capture_output=True,
            check=False,
        )
        _plist_set(
            plist_path,
            "NSLocalNetworkUsageDescription",
            "FastChrome uses localhost connections for its local memory governor, settings bridge, and developer servers.",
        )

        # Update localized InfoPlist.strings so macOS menu bar always displays FastChrome
        for lproj in res_dir.glob("*.lproj"):
            strings_file = lproj / "InfoPlist.strings"
            if strings_file.is_file():
                _plist_set(strings_file, "CFBundleName", "FastChrome")
                _plist_set(strings_file, "CFBundleDisplayName", "FastChrome")

        embedded_bin = app_path / "Contents" / "MacOS" / "Chromium"
        launcher_path = app_path / "Contents" / "MacOS" / "FastChromeLauncher"
        c_src = f"""#include <pthread/qos.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char *argv[]) {{
    /* Launch browser on Apple Silicon Performance Cores (P-cores) from instruction #1 */
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    char **args = (char **)calloc((size_t)argc + 12, sizeof(char *));
    int n = 0;
    args[n++] = "{python_exec}";
    args[n++] = "{cli_bin}";
    args[n++] = "launch";
    args[n++] = "--profile";
    args[n++] = "{args.profile}";
    args[n++] = "--binary";
    args[n++] = "{embedded_bin}";
    args[n++] = "--quiet";
    for (int i = 1; i < argc; i++) {{
        if (strncmp(argv[i], "-psn_", 5) != 0) {{
            args[n++] = argv[i];
        }}
    }}
    args[n] = NULL;
    execv("{python_exec}", args);
    return 1;
}}
"""
        c_tmp = app_path / "Contents" / "MacOS" / "_launcher.c"
        c_tmp.write_text(c_src, encoding="utf-8")
        compile_res = subprocess.run(
            ["clang", "-O2", str(c_tmp), "-o", str(launcher_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        c_tmp.unlink(missing_ok=True)
        if compile_res.returncode != 0:
            raise RuntimeError(f"Failed to compile native FastChromeLauncher: {compile_res.stderr}")
        launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        # Strip extended attributes / Finder detritus BEFORE codesign (otherwise macOS rejects signing)
        subprocess.run(["xattr", "-cr", str(app_path)], capture_output=True, check=False)
        sign_res = subprocess.run(
            ["codesign", "--force", "--deep", "--sign", "-", str(app_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if sign_res.returncode != 0:
            raise RuntimeError(f"codesign failed on {app_path}: {sign_res.stderr}")
    else:
        # Lightweight wrapper fallback if Chromium.app is in a custom path
        macos_dir = app_path / "Contents" / "MacOS"
        res_dir = app_path / "Contents" / "Resources"
        macos_dir.mkdir(parents=True, exist_ok=True)
        res_dir.mkdir(parents=True, exist_ok=True)
        if custom_icns.is_file():
            shutil.copy2(custom_icns, res_dir / "app.icns")
        plist_xml = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>FastChrome</string>
  <key>CFBundleDisplayName</key><string>FastChrome</string>
  <key>CFBundleIdentifier</key><string>dev.fastchrome.browser</string>
  <key>CFBundleVersion</key><string>0.3.3</string>
  <key>CFBundleShortVersionString</key><string>0.3.3</string>
  <key>CFBundleExecutable</key><string>FastChrome</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>app.icns</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
"""
        (app_path / "Contents" / "Info.plist").write_text(plist_xml, encoding="utf-8")
        launcher_path = macos_dir / "FastChrome"
        launcher_path.write_text(
            f'#!/bin/bash\nexec "{python_exec}" "{cli_bin}" launch --profile "{args.profile}" --quiet "$@"\n',
            encoding="utf-8",
        )
        launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    print(f"🔥 Installed standalone macOS app: {app_path}")
    print(f"   Default profile: {args.profile}")
    print("   Single Dock icon with running indicator + 'FastChrome' menu bar ready!")
    return 0


def cmd_import_chrome(args: argparse.Namespace) -> int:
    if args.list:
        profiles = scan_all_browser_profiles()
        if not profiles:
            print("No Chromium-family browser profiles found on this machine.")
            return 1
        print("Detected browser profiles:")
        for p in profiles:
            email = f" ({p['user']})" if p["user"] else ""
            print(f"  - [{p['browser_id']}] {p['browser_name']} | {p['profile_dir']:<11s} {p['profile_name']}{email}")
        return 0

    dest_dir = Path(
        os.path.abspath(os.path.expanduser(args.profile_dir or f"~/.fastchrome/profiles/{args.profile}"))
    )
    print(f"Importing [{args.browser}] profile '{args.from_profile}' -> {dest_dir}")
    if args.cookies:
        print("  Note: macOS will ask your permission to read Keychain Safe Storage.")
        print("  Close FastChrome first so the new Cookies DB is loaded cleanly on next launch.")
    report = import_from_chrome(
        dest_user_data_dir=dest_dir,
        chrome_profile_folder=args.from_profile,
        include_cookies=bool(args.cookies),
        browser_id=args.browser,
    )
    print("  Imported:", ", ".join(report.copied_items) if report.copied_items else "nothing found")
    if args.cookies:
        print(
            f"  Cookies migrated: {report.cookies_reencrypted} re-encrypted, "
            f"{report.cookies_skipped} skipped"
        )
    print("Done! Launch FastChrome to use your imported profile.")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    print("⚡ FastChrome Environment Doctor")
    print("-" * 44)
    try:
        cbin = find_chromium_binary()
        ver = subprocess.check_output([cbin, "--version"], text=True).strip()
        print(f"  [OK] Open-source Chromium: {ver} ({cbin})")
    except Exception as exc:
        print(f"  [MISSING] Open-source Chromium: {exc}")

    try:
        gbin = find_chrome_binary()
        gver = subprocess.check_output([gbin, "--version"], text=True).strip()
        print(f"  [OK] Stock Google Chrome:  {gver} ({gbin})")
    except Exception as exc:
        print(f"  [WARN] Stock Google Chrome (for benchmarks): {exc}")

    snap = measure_process_tree(os.getpid())
    print(f"  [OK] Kernel memory probe:  self phys={snap.phys_mb:.1f} MB, rss={snap.rss_mb:.1f} MB")
    print(f"  [OK] MV3 Turbo Engine:     {EXTENSION_DIR} ({'found' if EXTENSION_DIR.is_dir() else 'missing'})")
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    bench_script = REPO_ROOT / "benchmarks" / "bench.py"
    cmd = [sys.executable, str(bench_script), "--tabs", args.tabs, "--settle", str(args.settle)]
    if args.windowed:
        cmd.append("--windowed")
    return subprocess.call(cmd)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fastchrome",
        description="⚡ FastChrome — ultra-fast, infinite-tab, memory-efficient open-source Chromium",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="Launch FastChrome browser with active O(1) memory governor")
    p_launch.add_argument("--profile", choices=list(PROFILES), default="max")
    p_launch.add_argument("--binary", help="Path to Chromium binary")
    p_launch.add_argument("--profile-dir", help="Persistent user-data-dir path")
    p_launch.add_argument("--renderer-limit", type=int, help="Override max renderer processes")
    p_launch.add_argument("--hot-tabs", type=int, help="Override max hot tabs kept in RAM")
    p_launch.add_argument("--idle-sec", type=int, help="Override idle tab hibernation timeout (s)")
    p_launch.add_argument("--ram-limit", type=int, help="Override soft RAM ceiling in MB")
    p_launch.add_argument("--no-blocker", action="store_true", help="Disable built-in C++ tracker/ad blocker")
    p_launch.add_argument("--consolidate-sites", action="store_true", help="Enable --process-per-site (optional; full Site Isolation is ON by default)")
    p_launch.add_argument("--cdp-port", type=int, help="Fixed localhost CDP port")
    p_launch.add_argument("--poll-sec", type=float, default=3.0, help="Governor poll interval (s)")
    p_launch.add_argument("--no-governor", action="store_true", help="Launch flags only, without CDP daemon")
    p_launch.add_argument("--no-extension", action="store_true", help="Do not load FastChrome MV3 engine")
    p_launch.add_argument("--no-theme", action="store_true", help="Disable default FastChrome Flames browser theme")
    p_launch.add_argument("--no-onboarding", action="store_true", help="Skip first-run Chrome importer welcome screen")
    p_launch.add_argument("--quiet", action="store_true", help="Suppress live RAM status bar")
    p_launch.add_argument("urls", nargs="*", help="Optional URLs to open on launch")
    p_launch.set_defaults(func=cmd_launch)

    p_app = sub.add_parser("install-app", help="Install native macOS FastChrome.app into /Applications")
    p_app.add_argument("--app-dir", default="/Applications", help="Destination Applications directory")
    p_app.add_argument("--profile", choices=list(PROFILES), default="max")
    p_app.set_defaults(func=cmd_install_app)

    p_bench = sub.add_parser("bench", help="Run head-to-head Chrome vs. FastChrome benchmarks")
    p_bench.add_argument("--tabs", default="10,25,50,100", help="Comma-separated tab counts")
    p_bench.add_argument("--settle", type=float, default=6.0, help="Settle seconds per tab tier")
    p_bench.add_argument("--windowed", action="store_true", help="Run with visible windows")
    p_bench.set_defaults(func=cmd_bench)

    p_imp = sub.add_parser("import-chrome", help="Import bookmarks, history, site storage & optional cookies from Chrome/Brave/Arc/Edge")
    p_imp.add_argument("--list", action="store_true", help="List all detected Chrome/Brave/Arc/Edge profiles")
    p_imp.add_argument("--browser", default="chrome", help="Source browser id (chrome, chrome-beta, chrome-canary, brave, arc, edge, vivaldi)")
    p_imp.add_argument("--from-profile", default="Default", help="Profile folder name (e.g. 'Default', 'Profile 1')")
    p_imp.add_argument("--profile", choices=list(PROFILES), default="max", help="Destination FastChrome profile")
    p_imp.add_argument("--profile-dir", help="Custom destination FastChrome user-data-dir")
    p_imp.add_argument("--cookies", action="store_true", help="Also migrate encrypted login cookies (uses OS Keychain consent)")
    p_imp.set_defaults(func=cmd_import_chrome)

    p_doc = sub.add_parser("doctor", help="Verify Chromium, Chrome, and kernel memory instrumentation")
    p_doc.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    # Strip macOS LaunchServices -psn_* process serial number flags
    cleaned = [a for a in raw if not a.startswith("-psn_")]
    parser = build_parser()
    args = parser.parse_args(cleaned)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
