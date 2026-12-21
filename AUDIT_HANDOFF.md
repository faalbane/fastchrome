# FastChrome v0.3.0 — Adversarial Audit Report & Handoff (for Claude)

This document captures our **v0.3.0 adversarial engineering audit**, every bug/regression caught and fixed, verified 100-tab results, and the remaining frontier optimizations where Claude can push FastChrome even further before Product Hunt launch.

---

## 1. What Our Adversarial Audit Caught & Fixed (v0.2.0 → v0.3.0)

1. **11 Dead/Renamed Placebo Flags Removed (Binary Audit of Chromium 159 Framework):**
   - Inspected `/Applications/Chromium.app/Contents/Frameworks/Chromium Framework.framework/Chromium Framework` directly.
   - Removed 11 dead flags (`EnableParallelDownloading`, `OptimizationGuideModelDownloading`, `ProactiveTabFreezeAndDiscard`, `FreezeWhileKeepActive`, etc.) and replaced with binary-verified Chromium 159 features (`SkiaGraphite`, `BoostRenderProcessForLoading`, `ParallelDownloading`, `ZstdContentEncoding`, `MemoryPurgeInBackground`, `V8FlushCodeBasedOnTabVisibility`, `V8FlushBytecode`, `V8MemoryReducer`, `CompressParkableStrings`, `ReleaseResourceDecodedDataOnMemoryPressure`).
2. **Legacy GPU Flags Were Fighting `SkiaGraphite` (3.3× Speed Regression Fixed):**
   - Live ablation proved passing `--use-angle=metal --enable-oop-rasterization --enable-zero-copy --enable-gpu-rasterization --enable-accelerated-2d-canvas` slowed the workload from `130 ms` → `423 ms` and added `+323 ms` to cold startup. Removed completely.
3. **`--js-flags=--max-old-space-size=512` & `V8VmFuture` Regressed Startup & Speed:**
   - Ablation proved `--max-old-space-size=512` added `+179 ms` startup and `+29 ms` workload time; `V8VmFuture` added `+388 ms` startup. Both removed.
4. **`--enable-low-end-device-mode` Removed from `ultra`:**
   - Removing it dropped `ultra` speed from `177 ms` → **`100.3 ms`** and cold startup from `1,559 ms` → **`922 ms`** while keeping 100-tab RAM at **`422 MB` (-90%)**.
5. **Full Site Isolation Restored as Default (Zero Security Tradeoff):**
   - Benchmarking `FastChrome (strict-iso)` proved keeping full per-origin Site Isolation (removing `--process-per-site`) actually used **less RAM (`434 MB` vs `464 MB`)** and ran **faster (`136 ms` vs `150 ms`)** at 100 tabs! Flipped `strict_site_isolation = True` by default.
6. **Persistent Extension Path & `chrome.storage.session` Persistence:**
   - Fixed a major bug where `mkdtemp()` generated a new extension ID on every launch (wiping user whitelists & recompiling DNR rules on every boot). Extension now syncs deterministically to `<user_data_dir>/FastChromeEngine` and defers boot housekeeping by 1.5s.
   - Moved `lastActiveMap` into `chrome.storage.session` so timestamps survive MV3 service worker sleep.
7. **macOS `.app` `-psn_*` LaunchServices Crash Fixed + Dock-Matched Squircle Icon:**
   - Filtered macOS LaunchServices `-psn_*` arguments in both `FastChrome.app` launcher and `fastchrome/cli.py`.
   - Rebuilt `assets/fastchrome.icns` on Apple's exact `824×824`-in-`1024×1024` squircle grid to match Chrome's Dock size 1:1.
8. **Chrome Cookie & Profile Migration Added (`fastchrome import-chrome --cookies`):**
   - Copies Bookmarks, History, Favicons, Local Storage, IndexedDB via SQLite online backup (`Connection.backup`), and re-encrypts Chrome `v10` cookies using official macOS Keychain consent + native Apple `CommonCrypto` (`CCCrypt`) in memory.

---

## 2. Verified v0.3.0 Baseline (Apple M4 · 24 GB RAM · macOS 26.2 · Chromium 159)

| Browser | Cold Startup | Speed Workload | 10 Tabs | 25 Tabs | 50 Tabs | 100 Tabs | Procs @ 100 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Google Chrome (stock) | 3,261 ms | 1,384 ms *(167 ms warm)* | 772 MB | 1,354 MB | 2,202 MB | 4,041 MB | 108 |
| Ungoogled Chromium (stock) | 1,438 ms | 152 ms | 698 MB | 1,294 MB | 2,172 MB | 3,988 MB | 107 |
| FastChrome (`default`) | 1,157 ms | 150 ms | 399 MB | 420 MB | 403 MB | 464 MB | 10 |
| FastChrome (`strict-iso`) | 1,186 ms | 136 ms | 390 MB | 402 MB | 406 MB | 434 MB | 10 |
| FastChrome (`ultra`) | **922 ms** | **100 ms** | **366 MB** | **368 MB** | **378 MB** | **422 MB** | **9** |

---

## 3. Remaining Frontier Opportunities for Claude's Audit (To Go Even Further!)

1. **Form-Input Protection Before Tab Hibernation (`extension/background.js`):**
   - Add an optional lightweight check before `chrome.tabs.discard(tabId)` to skip tabs with unsaved `<input>`/`<textarea>`/`contenteditable` edits (via `chrome.scripting.executeScript` or lightweight content script).
2. **Real-World Website Load-Time Benchmark (`benchmarks/live_bench.py`) & Wake Latency:**
   - Measure real-world page load speed (`loadEventEnd` + bytes transferred + RAM) with our 80-rule C++ DNR blocker vs stock Chrome on top public sites, AND measure & publish **hibernated tab wake latency (ms)**.
3. **Compile the Python CDP Governor into a ~2 MB Native Swift/Rust Binary (or Pure-Extension Mode):**
   - The Python 3.14 governor daemon currently uses ~21 MB physical RAM outside Chromium's tree. A tiny native Swift/C daemon would drop that to ~2 MB and start in <5 ms — or test whether the MV3 extension alone already hits the exact same 422 MB at 100 tabs (making the external daemon optional!).
4. **Custom PGO + ThinLTO + `-O3` Chromium C++ Binary Release (`.dmg` / Homebrew Tap):**
   - Upstream Ungoogled Chromium for macOS may not always ship with full Google-scale PGO profiles. Running `.github/workflows/build-chromium.yml` with `chrome_pgo_phase = 2`, `-O3`, and our 6 C++ patches (rebased to the exact Chromium tag) + signing/packaging as a `.dmg` & Homebrew tap (`brew install faalbane/tap/fastchrome`) is the final leap from "fastest Chromium runtime" to "world's fastest standalone Chromium binary".
5. **Expand C++ DNR Ruleset & Add Live Blocked-Request Counter in Popup HUD:**
   - Expand `extension/turbo_rules.json` from 80 → ~500 curated rules (EasyList/EasyPrivacy top heavy domains) and display `Requests Blocked This Session` in `popup.html` for instant visual delight on Product Hunt!
6. **Double-Check `FastChrome.app` Dock Single-Icon Behavior:**
   - Because `FastChrome.app` spawns `/Applications/Chromium.app/Contents/MacOS/Chromium`, macOS shows both the launcher icon and Chromium's running icon in the Dock unless `FastChrome.app` embeds or symlinks the `Chromium.app` bundle inside `FastChrome.app` (or copies/rebrands the lightweight wrapper). Fixing that makes FastChrome look 100% like a single standalone native macOS browser in the Dock!
