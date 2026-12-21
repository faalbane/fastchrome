"""One-command Chrome -> FastChrome profile & cookie importer (zero dependencies).

Copies Bookmarks, History, Favicons, Local Storage, and IndexedDB safely via
SQLite online backup (`sqlite3.Connection.backup`).

With explicit `--cookies`, migrates Chrome's encrypted `v10` cookies into
FastChrome's Chromium profile using official OS Keychain consent dialogs
(`Chrome Safe Storage` -> `Chromium Safe Storage`) and Apple's native
`CommonCrypto` (`CCCrypt`) in memory — preserving Chromium 159's domain-hash
cookie format bit-for-bit without ever writing plaintext cookies or keys to disk.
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


def _cccrypt_aes128_cbc(key: bytes, data: bytes, encrypt: bool) -> bytes:
    """In-memory AES-128-CBC (PKCS#7) via macOS native libSystem CommonCrypto."""
    if len(key) != 16:
        raise ValueError("AES-128 key must be 16 bytes")
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.CCCrypt.argtypes = [
        ctypes.c_uint32,  # op
        ctypes.c_uint32,  # alg
        ctypes.c_uint32,  # options
        ctypes.c_void_p,  # key
        ctypes.c_size_t,  # keyLength
        ctypes.c_void_p,  # iv
        ctypes.c_void_p,  # dataIn
        ctypes.c_size_t,  # dataInLength
        ctypes.c_void_p,  # dataOut
        ctypes.c_size_t,  # dataOutAvailable
        ctypes.POINTER(ctypes.c_size_t),  # dataOutMoved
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
    """Decrypt a Chromium v10 encrypted_value with `src_key` and re-encrypt with `dst_key`.

    Preserves Chromium 130+/159's prepended 32-byte SHA-256 host_key digest bit-for-bit.
    """
    if not blob or len(blob) <= 3 or blob[:3] != b"v10":
        return blob
    plaintext = _cccrypt_aes128_cbc(src_key, blob[3:], encrypt=False)
    reencrypted = _cccrypt_aes128_cbc(dst_key, plaintext, encrypt=True)
    return b"v10" + reencrypted


def get_chrome_user_data_dir() -> Path:
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    return Path.home() / ".config" / "google-chrome"


def list_chrome_profiles(chrome_root: Path | None = None) -> list[dict[str, str]]:
    """Return available Google Chrome profiles with display names & emails."""
    root = chrome_root or get_chrome_user_data_dir()
    local_state = root / "Local State"
    profiles: list[dict[str, str]] = []
    if local_state.is_file():
        try:
            data = json.loads(local_state.read_text(encoding="utf-8"))
            cache = data.get("profile", {}).get("info_cache", {})
            for folder, info in sorted(cache.items()):
                profiles.append({
                    "dir": folder,
                    "name": str(info.get("name") or folder),
                    "user": str(info.get("user_name") or ""),
                })
        except (OSError, json.JSONDecodeError):
            pass
    if not profiles and (root / "Default").is_dir():
        profiles.append({"dir": "Default", "name": "Default", "user": ""})
    return profiles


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
            "Launch Chromium once first so 'Chromium Safe Storage' exists, and approve the macOS Keychain prompt."
        )
    return proc.stdout.strip()


def _sqlite_safe_copy(src: Path, dst: Path) -> bool:
    """Safely copy an active SQLite database using SQLite's online backup API."""
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Read-only immutable/normal backup handles locked Chrome DBs cleanly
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
    chrome_root: Path | None = None,
    src_secret_override: bytes | None = None,
    dst_secret_override: bytes | None = None,
) -> ImportReport:
    """Import Bookmarks, History, Favicons, Local Storage, IndexedDB, and optionally Cookies."""
    root = chrome_root or get_chrome_user_data_dir()
    src_dir = root / chrome_profile_folder
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Chrome profile directory not found: {src_dir}")

    dst_default = dest_user_data_dir / "Default"
    dst_default.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []

    # 1. Bookmarks (plain JSON)
    if (src_dir / "Bookmarks").is_file():
        shutil.copy2(src_dir / "Bookmarks", dst_default / "Bookmarks")
        copied.append("Bookmarks")

    # 2. SQLite databases (History, Favicons, Top Sites)
    for db_name in ("History", "Favicons", "Top Sites"):
        src_db = src_dir / db_name
        if src_db.is_file():
            try:
                _sqlite_safe_copy(src_db, dst_default / db_name)
                copied.append(db_name)
            except sqlite3.Error:
                pass

    # 3. Local Storage & IndexedDB (site state / tokens stored in web storage)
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

    # 4. Optional Cookies migration (explicit user opt-in)
    if include_cookies:
        src_cookies = src_dir / "Cookies"
        if not src_cookies.is_file():
            # Newer Chromium/Chrome stores Cookies under Network/Cookies
            src_cookies = src_dir / "Network" / "Cookies"
        if not src_cookies.is_file():
            raise FileNotFoundError(f"No Chrome Cookies database found under {src_dir}")

        dst_cookies = dst_default / "Cookies"
        # Mirror Chromium's Network/Cookies layout too so Chromium 159 finds it immediately
        dst_net_cookies = dst_default / "Network" / "Cookies"
        _sqlite_safe_copy(src_cookies, dst_net_cookies)

        if platform.system() == "Darwin":
            src_secret = src_secret_override or _read_keychain_secret("Chrome Safe Storage", "Chrome")
            dst_secret = dst_secret_override or _read_keychain_secret("Chromium Safe Storage", "Chromium")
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
            # On Linux basic/peanuts storage, Cookies DB is directly compatible
            conn = sqlite3.connect(str(dst_net_cookies))
            try:
                cookies_reencrypted = int(conn.execute("SELECT COUNT(*) FROM cookies").fetchone()[0])
            finally:
                conn.close()

        # Also place copy at Default/Cookies for compatibility
        shutil.copy2(dst_net_cookies, dst_cookies)
        copied.append(f"Cookies ({cookies_reencrypted} re-encrypted)")

    return ImportReport(
        source_profile=str(src_dir),
        dest_profile_dir=str(dest_user_data_dir),
        copied_items=copied,
        cookies_reencrypted=cookies_reencrypted,
        cookies_skipped=cookies_skipped,
    )
