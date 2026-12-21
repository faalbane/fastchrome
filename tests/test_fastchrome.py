"""Unit tests for FastChrome profiles, flags, DNR rules, and kernel memory telemetry."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from fastchrome.memory import measure_process_tree
from fastchrome.profiles import PROFILES, build_chromium_flags, seed_profile_preferences

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestFastChromeCore(unittest.TestCase):
    def test_profiles_and_flags(self) -> None:
        for name, profile in PROFILES.items():
            flags = build_chromium_flags(profile, "/tmp/test-profile", 9222)
            self.assertIn(f"--renderer-process-limit={profile.renderer_process_limit}", flags)
            self.assertIn("--enable-gpu-rasterization", flags)
            self.assertIn("--enable-zero-copy", flags)
            self.assertIn("--enable-quic", flags)
            self.assertTrue(any(f.startswith("--disable-features=") for f in flags))
            self.assertTrue(any(f.startswith("--enable-features=") for f in flags))
            if name == "ultra":
                self.assertIn("--enable-low-end-device-mode", flags)
            else:
                self.assertNotIn("--enable-low-end-device-mode", flags)

    def test_seed_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seed_profile_preferences(tmp, PROFILES["turbo"])
            prefs = json.loads((Path(tmp) / "Default" / "Preferences").read_text(encoding="utf-8"))
            self.assertEqual(prefs["net"]["network_prediction_options"], 2)
            self.assertEqual(prefs["performance_tuning"]["high_efficiency_mode"]["state"], 2)
            self.assertFalse(prefs["background_mode"]["enabled"])

    def test_extension_manifest_and_dnr_rules(self) -> None:
        manifest = json.loads((REPO_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        rules = json.loads((REPO_ROOT / "extension" / "turbo_rules.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("declarativeNetRequest", manifest["permissions"])
        self.assertGreaterEqual(len(rules), 20)
        ids = [r["id"] for r in rules]
        self.assertEqual(len(ids), len(set(ids)), "DNR rule IDs must be unique")

    def test_measure_self_process(self) -> None:
        snap = measure_process_tree(os.getpid())
        self.assertGreaterEqual(snap.process_count, 1)
        self.assertGreater(snap.total_phys_footprint_bytes, 0)
        self.assertGreater(snap.total_rss_bytes, 0)


if __name__ == "__main__":
    unittest.main()
