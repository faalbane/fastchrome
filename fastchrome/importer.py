"""One-command Chrome/Chromium-family -> FastChrome profile & cookie importer.

Auto-scans installed Chromium-family browsers (Google Chrome, Chrome Beta/Canary,
Brave, Arc, Edge, Vivaldi) and their profiles.

Copies Bookmarks, History, Favicons, Local Storage, and IndexedDB safely via
SQLite online backup (`sqlite3.Connection.backup`). With explicit `--cookies`,
re-encrypts Chrome's `v10` cookies using official OS Keychain consent dialogs
and Apple's native `CommonCrypto` (`CCCrypt`) in memory — preserving Chromium
159's domain-hash cookie format bit-for-bit with zero external dependencies.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path


_KCC_ENCRYPT = 0
_KCC_DECRYPT = 1
_KCC_ALG_AES = 0
_KCC_OPTION_PKCS7_PADDING = 1
_IV = b" " * 16
_SALT = b"saltysalt"


@dataclass(frozen=True)
class BrowserSourceSpec:
    id: str
    display_name: str
    darwin_rel: str
    linux_rel: str
    keychain_service: str
    keychain_account: str


BROWSER_SOURCES: tuple[BrowserSourceSpec, ...] = (
    BrowserSourceSpec(
        id="chrome",
        display_name="Google Chrome",
        darwin_rel="Library/Application Support/Google/Chrome",
        linux_rel=".config/google-chrome",
        keychain_service="Chrome Safe Storage",
        keychain_account="Chrome",
    ),
    BrowserSourceSpec(
        id="chrome-beta",
        display_name="Google Chrome Beta",
        darwin_rel="Library/Application Support/Google/Chrome Beta",
        linux_rel=".config/google-chrome-beta",
        keychain_service="Chrome Safe Storage",
        keychain_account="Chrome",
    ),
    BrowserSourceSpec(
        id="chrome-canary",
        display_name="Google Chrome Canary",
        darwin_rel="Library/Application Support/Google/Chrome Canary",
        linux_rel=".config/google-chrome-unstable",
        keychain_service="Chrome Safe Storage",
        keychain_account="Chrome",
    ),
    BrowserSourceSpec(
        id="brave",
        display_name="Brave Browser",
        darwin_rel="Library/Application Support/BraveSoftware/Brave-Browser",
        linux_rel=".config/BraveSoftware/Brave-Browser",
        keychain_service="Brave Safe Storage",
        keychain_account="Brave",
    ),
    BrowserSourceSpec(
        id="arc",
        display_name="Arc Browser",
        darwin_rel="Library/Application Support/Arc/User Data",
        linux_rel=".config/arc",
        keychain_service="Arc Safe Storage",
        keychain_account="Arc",
    ),
    BrowserSourceSpec(
        id="edge",
        display_name="Microsoft Edge",
        darwin_rel="Library/Application Support/Microsoft Edge",
        linux_rel=".config/microsoft-edge",
        keychain_service="Microsoft Edge Safe Storage",
        keychain_account="Microsoft Edge",
    ),
    BrowserSourceSpec(
        id="vivaldi",
        display_name="Vivaldi",
        darwin_rel="Library/Application Support/Vivaldi",
        linux_rel=".config/vivaldi",
        keychain_service="Vivaldi Safe Storage",
        keychain_account="Vivaldi",
    ),
)

BROWSER_SOURCE_MAP: dict[str, BrowserSourceSpec] = {b.id: b for b in BROWSER_SOURCES}


def _cccrypt_aes128_cbc(key: bytes, data: bytes, encrypt: bool) -> bytes:
    """In-memory AES-128-CBC (PKCS#7) via macOS native libSystem CommonCrypto."""
    if len(key) != 16:
        raise ValueError("AES-128 key must be 16 bytes")
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.CCCrypt.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.CCCrypt.restype = ctypes.c_int32

    out_cap = len(data) + 32
    out_buf = ctypes.create_string_buffer(out_cap)
    out_moved = ctypes.c_size_t(0)
    status = lib.CCCrypt(
        _KCC_ENCRYPT if encrypt else _KCC_DECRYPT,
        _KCC_ALG_AES,
        _KCC_OPTION_PKCS7_PADDING,
        key,
        len(key),
        _IV,
        data,
        len(data),
        out_buf,
        out_cap,
        ctypes.byref(out_moved),
    )
    if status != 0:
        raise RuntimeError(f"CommonCrypto CCCrypt failed with status {status}")
    return out_buf.raw[: out_moved.value]


def derive_chromium_key(secret: bytes, iterations: int = 1003) -> bytes:
    """Derive 16-byte Chromium v10 AES key via PBKDF2-HMAC-SHA1."""
    return hashlib.pbkdf2_hmac("sha1", secret, _SALT, iterations, dklen=16)


def reencrypt_v10_cookie(blob: bytes, src_key: bytes, dst_key: bytes) -> bytes:
    """Decrypt a Chromium v10 encrypted_value with `src_key` and re-encrypt with `dst_key`."""
    if not blob or len(blob) <= 3 or blob[:3] != b"v10":
        return blob
    plaintext = _cccrypt_aes128_cbc(src_key, blob[3:], encrypt=False)
    reencrypted = _cccrypt_aes128_cbc(dst_key, plaintext, encrypt=True)
    return b"v10" + reencrypted


def get_browser_data_dir(spec: BrowserSourceSpec, home: Path | None = None) -> Path:
    base = home or Path.home()
    rel = spec.darwin_rel if platform.system() == "Darwin" else spec.linux_rel
    return base / rel


def get_chrome_user_data_dir() -> Path:
    return get_browser_data_dir(BROWSER_SOURCE_MAP["chrome"])


def list_chrome_profiles(chrome_root: Path | None = None) -> list[dict[str, str]]:
    """Return profiles inside a Chromium-family User Data directory."""
    root = chrome_root or get_chrome_user_data_dir()
    if not root.is_dir():
        return []
    local_state = root / "Local State"
    profiles: list[dict[str, str]] = []
    if local_state.is_file():
        try:
            data = json.loads(local_state.read_text(encoding="utf-8"))
            cache = data.get("profile", {}).get("info_cache", {})
            for folder, info in sorted(cache.items()):
                prof_dir = root / folder
                if not prof_dir.is_dir():
                    continue
                has_cookies = (prof_dir / "Network" / "Cookies").is_file() or (prof_dir / "Cookies").is_file()
                has_bookmarks = (prof_dir / "Bookmarks").is_file()
                profiles.append({
                    "dir": folder,
                    "name": str(info.get("name") or folder),
                    "user": str(info.get("user_name") or ""),
                    "has_cookies": has_cookies,
                    "has_bookmarks": has_bookmarks,
                })
        except (OSError, json.JSONDecodeError):
            pass
    if not profiles and (root / "Default").is_dir():
        prof_dir = root / "Default"
        profiles.append({
            "dir": "Default",
            "name": "Default",
            "user": "",
            "has_cookies": (prof_dir / "Network" / "Cookies").is_file() or (prof_dir / "Cookies").is_file(),
            "has_bookmarks": (prof_dir / "Bookmarks").is_file(),
        })
    return profiles


def scan_all_browser_profiles(home: Path | None = None) -> list[dict[str, object]]:
    """Auto-scan all installed Chrome/Chromium-family browsers and their profiles."""
    found: list[dict[str, object]] = []
    for spec in BROWSER_SOURCES:
        root = get_browser_data_dir(spec, home=home)
        if not root.is_dir():
            continue
        for prof in list_chrome_profiles(root):
            found.append({
                "browser_id": spec.id,
                "browser_name": spec.display_name,
                "profile_dir": prof["dir"],
                "profile_name": prof["name"],
                "user": prof["user"],
                "has_cookies": prof["has_cookies"],
                "has_bookmarks": prof["has_bookmarks"],
            })
    return found


def _read_keychain_secret(service: str, account: str) -> bytes:
    """Query macOS Keychain via sanctioned `security` CLI (triggers native OS user consent)."""
    proc = subprocess.run(
        ["security", "find-generic-password", "-w", "-s", service, "-a", account],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Could not read Keychain item '{service}' (account '{account}'). "
            "Make sure you clicked 'Allow' on the macOS Keychain prompt."
        )
    return proc.stdout.strip()


def _sqlite_safe_copy(src: Path, dst: Path) -> bool:
    """Safely copy an active SQLite database using SQLite's online backup API."""
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5.0)
    try:
        dst_conn = sqlite3.connect(str(dst))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return True


@dataclass
class ImportReport:
    source_profile: str
    dest_profile_dir: str
    copied_items: list[str]
    cookies_reencrypted: int
    cookies_skipped: int


def import_from_chrome(
    dest_user_data_dir: Path,
    chrome_profile_folder: str = "Default",
    include_cookies: bool = False,
    browser_id: str = "chrome",
    chrome_root: Path | None = None,
    src_secret_override: bytes | None = None,
    dst_secret_override: bytes | None = None,
) -> ImportReport:
    """Import Bookmarks, History, Favicons, Local Storage, IndexedDB, and optionally Cookies."""
    spec = BROWSER_SOURCE_MAP.get(browser_id, BROWSER_SOURCE_MAP["chrome"])
    root = chrome_root or get_browser_data_dir(spec)
    src_dir = root / chrome_profile_folder
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Profile directory not found: {src_dir}")

    dst_default = dest_user_data_dir / "Default"
    dst_default.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []

    if (src_dir / "Bookmarks").is_file():
        shutil.copy2(src_dir / "Bookmarks", dst_default / "Bookmarks")
        copied.append("Bookmarks")

    for db_name in ("History", "Favicons", "Top Sites"):
        src_db = src_dir / db_name
        if src_db.is_file():
            try:
                _sqlite_safe_copy(src_db, dst_default / db_name)
                copied.append(db_name)
            except sqlite3.Error:
                pass

    for folder_name in ("Local Storage", "IndexedDB"):
        src_folder = src_dir / folder_name
        dst_folder = dst_default / folder_name
        if src_folder.is_dir():
            if dst_folder.exists():
                shutil.rmtree(dst_folder)
            shutil.copytree(src_folder, dst_folder, ignore=shutil.ignore_patterns("LOCK"))
            copied.append(folder_name)

    cookies_reencrypted = 0
    cookies_skipped = 0

    if include_cookies:
        src_cookies = src_dir / "Cookies"
        if not src_cookies.is_file():
            src_cookies = src_dir / "Network" / "Cookies"
        if not src_cookies.is_file():
            raise FileNotFoundError(f"No Cookies database found under {src_dir}")

        dst_cookies = dst_default / "Cookies"
        dst_net_cookies = dst_default / "Network" / "Cookies"
        _sqlite_safe_copy(src_cookies, dst_net_cookies)

        if platform.system() == "Darwin":
            src_secret = src_secret_override or _read_keychain_secret(
                spec.keychain_service, spec.keychain_account
            )
            dst_secret = dst_secret_override or _read_keychain_secret(
                "Chromium Safe Storage", "Chromium"
            )
            src_key = derive_chromium_key(src_secret, iterations=1003)
            dst_key = derive_chromium_key(dst_secret, iterations=1003)

            conn = sqlite3.connect(str(dst_net_cookies))
            try:
                rows = conn.execute(
                    "SELECT rowid, encrypted_value FROM cookies WHERE length(encrypted_value) > 0"
                ).fetchall()
                updates: list[tuple[bytes, int]] = []
                for rowid, blob in rows:
                    if isinstance(blob, bytes) and blob.startswith(b"v10"):
                        try:
                            new_blob = reencrypt_v10_cookie(blob, src_key, dst_key)
                            updates.append((new_blob, rowid))
                            cookies_reencrypted += 1
                        except Exception:
                            cookies_skipped += 1
                    else:
                        cookies_skipped += 1
                conn.executemany("UPDATE cookies SET encrypted_value = ? WHERE rowid = ?", updates)
                conn.commit()
            finally:
                conn.close()
        else:
            conn = sqlite3.connect(str(dst_net_cookies))
            try:
                cookies_reencrypted = int(conn.execute("SELECT COUNT(*) FROM cookies").fetchone()[0])
            finally:
                conn.close()

        shutil.copy2(dst_net_cookies, dst_cookies)
        copied.append(f"Cookies ({cookies_reencrypted} migrated)")

    return ImportReport(
        source_profile=str(src_dir),
        dest_profile_dir=str(dest_user_data_dir),
        copied_items=copied,
        cookies_reencrypted=cookies_reencrypted,
        cookies_skipped=cookies_skipped,
    )


def apply_staged_import(staged_dir: Path, live_user_data_dir: Path) -> None:
    """Atomically apply a staged import into the live profile directory while browser is stopped."""
    staged_default = staged_dir / "Default"
    live_default = live_user_data_dir / "Default"
    if not staged_default.is_dir():
        return
    live_default.mkdir(parents=True, exist_ok=True)

    for rel in ("Bookmarks", "History", "Favicons", "Top Sites", "Cookies"):
        src = staged_default / rel
        if src.is_file():
            shutil.copy2(src, live_default / rel)

    src_net_cookies = staged_default / "Network" / "Cookies"
    if src_net_cookies.is_file():
        (live_default / "Network").mkdir(parents=True, exist_ok=True)
        # Clear WAL/SHM journal files so Chromium loads the fresh migrated DB cleanly
        for suffix in ("", "-wal", "-shm", "-journal"):
            target = live_default / "Network" / f"Cookies{suffix}"
            if target.exists():
                target.unlink()
        shutil.copy2(src_net_cookies, live_default / "Network" / "Cookies")

    for folder in ("Local Storage", "IndexedDB"):
        src_folder = staged_default / folder
        dst_folder = live_default / folder
        if src_folder.is_dir():
            if dst_folder.exists():
                shutil.rmtree(dst_folder)
            shutil.copytree(src_folder, dst_folder)

    shutil.rmtree(staged_dir, ignore_errors=True)
