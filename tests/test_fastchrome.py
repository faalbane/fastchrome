"""Unit tests for FastChrome v0.3.0 profiles, flags, DNR rules, and kernel memory telemetry."""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastchrome.governor import stage_extension_for_profile
from fastchrome.importer import (
    _cccrypt_aes128_cbc,
    derive_chromium_key,
    import_from_chrome,
    reencrypt_v10_cookie,
)
from fastchrome.memory import measure_process_tree
from fastchrome.profiles import PROFILES, build_chromium_flags, seed_profile_preferences

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestFastChromeCore(unittest.TestCase):
    def test_profiles_and_verified_flags(self) -> None:
        for _name, profile in PROFILES.items():
            flags = build_chromium_flags(profile, "/tmp/test-profile", 9222)
            self.assertIn(f"--renderer-process-limit={profile.renderer_process_limit}", flags)
            self.assertIn("--enable-quic", flags)
            # Ensure regression-causing legacy flags are absent
            self.assertNotIn("--use-angle=metal", flags)
            self.assertNotIn("--enable-low-end-device-mode", flags)
            self.assertFalse(any(f.startswith("--js-flags=") for f in flags))
            # Ensure verified Chromium 159 features are present
            en_flag = next(f for f in flags if f.startswith("--enable-features="))
            self.assertIn("SkiaGraphite", en_flag)
            self.assertIn("BoostRenderProcessForLoading", en_flag)
            self.assertIn("ParallelDownloading", en_flag)
            self.assertIn("MemoryPurgeInBackground", en_flag)
            self.assertIn("V8FlushCodeBasedOnTabVisibility", en_flag)

    def test_seed_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seed_profile_preferences(tmp, PROFILES["turbo"])
            prefs = json.loads((Path(tmp) / "Default" / "Preferences").read_text(encoding="utf-8"))
            self.assertEqual(prefs["net"]["network_prediction_options"], 2)
            self.assertEqual(prefs["performance_tuning"]["high_efficiency_mode"]["state"], 2)
            self.assertFalse(prefs["background_mode"]["enabled"])

    def test_persistent_extension_staging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "FastChromeEngine"
            out = stage_extension_for_profile(REPO_ROOT / "extension", PROFILES["turbo"], dest_dir=dest)
            self.assertEqual(out, dest)
            self.assertTrue((dest / "manifest.json").is_file())
            self.assertTrue((dest / "icons" / "icon128.png").is_file())
            self.assertTrue((dest / "config.json").is_file())

    def test_extension_manifest_and_dnr_rules(self) -> None:
        manifest = json.loads((REPO_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        rules = json.loads((REPO_ROOT / "extension" / "turbo_rules.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("declarativeNetRequest", manifest["permissions"])
        self.assertGreaterEqual(len(rules), 80)
        ids = [r["id"] for r in rules]
        self.assertEqual(len(ids), len(set(ids)), "DNR rule IDs must be unique")

    def test_measure_self_process(self) -> None:
        snap = measure_process_tree(os.getpid())
        self.assertGreaterEqual(snap.process_count, 1)
        self.assertGreater(snap.total_phys_footprint_bytes, 0)
        self.assertGreater(snap.total_rss_bytes, 0)

    def test_chrome_cookie_reencryption_roundtrip(self) -> None:
        if platform.system() != "Darwin":
            return
        src_secret = b"synthetic-chrome-secret"
        dst_secret = b"synthetic-chromium-secret"
        src_key = derive_chromium_key(src_secret)
        dst_key = derive_chromium_key(dst_secret)
        # Simulate Chromium 159 payload: 32-byte host hash + cookie value
        fake_payload = (b"\xab" * 32) + b"session_token=fastchrome_ok"
        chrome_blob = b"v10" + _cccrypt_aes128_cbc(src_key, fake_payload, encrypt=True)

        migrated = reencrypt_v10_cookie(chrome_blob, src_key, dst_key)
        self.assertTrue(migrated.startswith(b"v10"))
        self.assertNotEqual(migrated, chrome_blob)
        decrypted = _cccrypt_aes128_cbc(dst_key, migrated[3:], encrypt=False)
        self.assertEqual(decrypted, fake_payload)

    def test_import_from_synthetic_chrome_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chrome_root = Path(tmp) / "Chrome"
            src_def = chrome_root / "Default"
            (src_def / "Network").mkdir(parents=True)
            (src_def / "Bookmarks").write_text('{"roots":{}}', encoding="utf-8")

            src_secret = b"synthetic-src"
            dst_secret = b"synthetic-dst"
            conn = sqlite3.connect(str(src_def / "Network" / "Cookies"))
            conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, encrypted_value BLOB)")
            if platform.system() == "Darwin":
                blob = b"v10" + _cccrypt_aes128_cbc(derive_chromium_key(src_secret), b"auth=12345", encrypt=True)
            else:
                blob = b"v10plain"
            conn.execute("INSERT INTO cookies VALUES ('example.com', 'sid', ?)", (blob,))
            conn.commit()
            conn.close()

            dst_profile = Path(tmp) / "FastChromeProfile"
            report = import_from_chrome(
                dest_user_data_dir=dst_profile,
                chrome_profile_folder="Default",
                include_cookies=True,
                chrome_root=chrome_root,
                src_secret_override=src_secret,
                dst_secret_override=dst_secret,
            )
            self.assertIn("Bookmarks", report.copied_items)
            self.assertEqual(report.cookies_reencrypted, 1)
            self.assertTrue((dst_profile / "Default" / "Network" / "Cookies").is_file())


if __name__ == "__main__":
    unittest.main()
