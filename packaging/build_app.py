#!/usr/bin/python3
"""Builds FastChrome.app: ungoogled-chromium's app, our launcher, our name and icon.

    packaging/build_app.py                        # dist/FastChrome.app, for this Mac only
    packaging/build_app.py --install              # the same, into /Applications
    packaging/build_app.py --sign "Developer ID Application: ..."   # to give to others

The engine comes from --engine, or is downloaded from ungoogled-chromium's GitHub releases at the
version and checksum pinned in engine.json. It is not modified: only the bundle around it is.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
ENGINE = json.loads((ROOT / "packaging/engine.json").read_text())
VERSION = re.findall(r'^version = "(.+)"', (ROOT / "Cargo.toml").read_text(), re.M)[0]
TARGETS = {"arm64": "aarch64-apple-darwin", "x86_64": "x86_64-apple-darwin"}


def run(*cmd: str | Path, **kw: object) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([str(c) for c in cmd], check=True, **kw)  # type: ignore[call-overload,no-any-return]


def download_engine(arch: str, into: Path) -> Path:
    """Fetches the pinned release and returns the Chromium.app copied out of it."""
    version, want = ENGINE["version"], ENGINE["sha256"][arch]
    name = f"ungoogled-chromium_{version}_{arch}-macos.dmg"
    dmg = DIST / name
    if not dmg.is_file():
        url = f"https://github.com/ungoogled-software/ungoogled-chromium-macos/releases/download/{version}/{name}"
        print(f"Downloading {url}")
        DIST.mkdir(exist_ok=True)
        partial = dmg.with_suffix(".part")
        with urllib.request.urlopen(url) as resp, partial.open("wb") as out:
            shutil.copyfileobj(resp, out)
        partial.rename(dmg)
    got = hashlib.sha256(dmg.read_bytes()).hexdigest()
    if got != want:
        dmg.unlink()
        sys.exit(f"{name} has checksum {got}, expected {want}")

    mount = into / "mount"
    mount.mkdir()
    run("hdiutil", "attach", dmg, "-nobrowse", "-readonly", "-quiet", "-mountpoint", mount)
    try:
        run("ditto", mount / "Chromium.app", into / "Chromium.app")
    finally:
        run("hdiutil", "detach", mount, "-quiet")
    return into / "Chromium.app"


def rebrand(app: Path, bundle_id: str) -> None:
    contents = app / "Contents"
    info_path = contents / "Info.plist"
    info = plistlib.loads(info_path.read_bytes())
    info |= {
        "CFBundleIdentifier": bundle_id,
        "CFBundleName": "FastChrome",
        "CFBundleDisplayName": "FastChrome",
        "CFBundleExecutable": "FastChrome",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
    }
    # The compiled asset catalogue would win over app.icns.
    info.pop("CFBundleIconName", None)
    (contents / "Resources/Assets.car").unlink(missing_ok=True)
    shutil.copyfile(ROOT / "assets/fastchrome.icns", contents / "Resources/app.icns")
    info["NSLocalNetworkUsageDescription"] = info["NSLocalNetworkUsageDescription"].replace("Chromium", "FastChrome")
    info_path.write_bytes(plistlib.dumps(info))

    # Permission prompts ("Once Chromium has access, ...") and the menu bar name, per language.
    def rename(line: re.Match[str]) -> str:
        key, value = line.groups()
        copyright = key in ("NSHumanReadableCopyright", "CFBundleGetInfoString")
        return line[0] if copyright else f"{key} = {value.replace('Chromium', 'FastChrome')}"

    for path in (contents / "Resources").glob("*.lproj/InfoPlist.strings"):
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r'^(\w+|"[^"]+") = (".*";)$', rename, text, flags=re.M), encoding="utf-8")


def code_objects(app: Path) -> list[Path]:
    """Everything that carries its own signature, innermost first."""
    framework = next((app / "Contents/Frameworks").glob("*.framework"))
    version = (framework / "Versions/Current").resolve()
    helpers = sorted((version / "Helpers").iterdir())
    return [
        *sorted((version / "Libraries").glob("*.dylib")),
        *[h for h in helpers if h.suffix != ".app"],
        *[h for h in helpers if h.suffix == ".app"],
        framework,
        app / "Contents/MacOS/Chromium",
        app,
    ]


def entitlements(path: Path) -> bytes:
    out = run("codesign", "-d", "--entitlements", "-", "--xml", path, capture_output=True)
    return out.stdout


def sign(app: Path, identity: str) -> None:
    """Re-signs with the hardened runtime, giving each piece the entitlements upstream gave it."""
    local = identity == "-"
    for path in code_objects(app):
        # Our launcher becomes the engine, so macOS must allow both the same things.
        granted = entitlements(app / "Contents/MacOS/Chromium" if path == app else path)
        with tempfile.NamedTemporaryFile(suffix=".plist") as f:
            f.write(granted)
            f.flush()
            cmd = ["codesign", "--force", "--sign", identity]
            if not local:
                cmd += ["--timestamp", "--options", "runtime"]
            if granted:
                cmd += ["--entitlements", f.name]
            run(*cmd, path, stderr=subprocess.DEVNULL if local else None)
    run("codesign", "--verify", "--deep", "--strict", app)


def install(app: Path, target: Path) -> None:
    """Swaps the new app in with renames, so a failure never leaves half an app behind."""
    running = subprocess.run(["pgrep", "-f", f"{target}/Contents/"], capture_output=True).returncode == 0
    if running:
        sys.exit(f"Quit FastChrome first, then run this again. The new version is ready at {app}")
    incoming, outgoing = target.with_name(".FastChrome-new.app"), target.with_name(".FastChrome-old.app")
    for leftover in (incoming, outgoing):
        if leftover.exists():
            shutil.rmtree(leftover)
    run("cp", "-cR", app, incoming)
    if target.exists():
        target.rename(outgoing)
    incoming.rename(target)
    shutil.rmtree(outgoing, ignore_errors=True)
    shutil.rmtree(app)
    print(f"Installed {target}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", type=Path, help="use this Chromium.app instead of downloading one")
    ap.add_argument("--arch", choices=TARGETS, default=os.uname().machine)
    ap.add_argument("--sign", default="-", metavar="IDENTITY", help="signing identity (default: none, for this Mac only)")
    ap.add_argument("--bundle-id", default="dev.fastchrome.browser", help="change this for a test build")
    ap.add_argument("--install", action="store_true", help="move the result into /Applications")
    args = ap.parse_args()

    target = TARGETS[args.arch]
    # Rust puts source paths into its error messages. Leave the builder's home folder out of them.
    no_home = {**os.environ, "CARGO_ENCODED_RUSTFLAGS": f"--remap-path-prefix={Path.home()}=~"}
    run("cargo", "build", "--release", "--locked", "--target", target, cwd=ROOT, env=no_home)

    DIST.mkdir(exist_ok=True)
    app = DIST / "FastChrome.app"
    shutil.rmtree(app, ignore_errors=True)
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        engine = args.engine or download_engine(args.arch, Path(tmp))
        run("cp", "-cR", engine, app)  # copy-on-write: no extra disk space on APFS
    run("xattr", "-cr", app)
    shutil.copy2(ROOT / "target" / target / "release/fastchrome", app / "Contents/MacOS/FastChrome")
    rebrand(app, args.bundle_id)
    sign(app, args.sign)
    print(f"Built {app} ({VERSION}, engine {ENGINE['version'] if not args.engine else args.engine})")
    if args.install:
        install(app, Path("/Applications/FastChrome.app"))


if __name__ == "__main__":
    main()
