# FastChrome v0.3.4 — Adversarial Audit Report & Handoff (for Claude)

This document summarizes everything already built, benchmarked, and fixed through **v0.3.4**, plus the **exact remaining frontier optimizations** where your next audit can push FastChrome even further before the Product Hunt launch.

---

## 1. Everything Already Engineered & Verified (v0.1.0 → v0.3.4)

### Engine & Binary-Verified Chromium 159 Flag Stack (`fastchrome/profiles.py`)
- Audited `/Applications/Chromium.app` binary directly; removed **11 dead/renamed placebo flags**.
- Removed legacy GPU flags (`--use-angle=metal`, `--enable-oop-rasterization`, `--enable-zero-copy`, `--enable-gpu-rasterization`, `--enable-accelerated-2d-canvas`) after ablation proved they fought Chromium 159's native Apple Metal **`SkiaGraphite`** and caused a **3.3× speed regression** and `+323 ms` startup delay.
- Removed `--js-flags=--max-old-space-size`, `V8VmFuture`, and `--enable-low-end-device-mode` after ablation proved they hurt startup (`+179–388 ms`) and foreground rendering.
- Kept **only empirically verified wins**: `SkiaGraphite`, `BoostRenderProcessForLoading`, `ParallelDownloading`, `ZstdContentEncoding`, `AsyncDns`, `WebAssemblyTiering`, `PartitionAllocMemoryReclaimer`, `PartitionAllocEventuallyZeroFreedMemory`, `MemoryPurgeInBackground`, `V8FlushCodeBasedOnTabVisibility`, `V8FlushBytecode`, `V8MemoryReducer`, `CompressParkableStrings`, `ReleaseResourceDecodedDataOnMemoryPressure`, `UrgentPageDiscarding`, `IntensiveWakeUpThrottling`, `--enable-quic`, `--aggressive-cache-discard`, and lightweight DNS prefetch + TLS preconnect (`network_prediction_options: 0`) while keeping heavy `Prerender2` / `NoStatePrefetch` / `SpeculationRulesPrefetch` / `BackForwardCache` / `SpareRendererForSitePerProcess` disabled.
- **Full Site Isolation ON by default:** Benchmarking proved `strict-iso` achieved **434 MB (-89%) at 100 tabs** while running faster (`136 ms` vs `150 ms`) than `--process-per-site`—zero security compromise.

### Adaptive Auto-Turbo O(1) Memory Engine (`extension/` + `fastchrome/governor.py`)
- Native MV3 `chrome.tabs.discard()` LRU hibernator with **adaptive hot-tab scaling** (4 hot tabs → 3 at 15+ tabs → 2 at 40+ tabs), 30s idle hibernation even on 2–4 heavy mega-SPA tabs (Gmail/YouTube/X), zero-jitter in-memory tab timestamp cache with debounced `chrome.storage.session` flush, and zero work during `⌘T` new tab creation.
- Concurrent non-blocking CDP Memory Governor (`ThreadPoolExecutor`, 0.8s socket timeout) that triggers `Memory.forciblyPurgeJavaScriptMemory`, `Page.setWebLifecycleState("frozen")`, and browser/GPU `Memory.simulatePressureNotification("critical")` across all non-active tabs when total physical footprint exceeds `768 MB`.
- **80-rule native C++ `declarativeNetRequest` tracker/ad blocker** (`extension/turbo_rules.json`) running on Chromium's network thread with zero JS overhead.
- Minimal **Auto Turbo** toolbar HUD (`extension/popup.html`) displaying **live macOS kernel physical RAM**, Active vs. Sleeping tabs, 1-click site whitelist, and `Settings & Import from Chrome`.

### Blazing-Fast Multi-Browser Importer & Standalone macOS App (`fastchrome/importer.py`, `bridge.py`, `cli.py`)
- Auto-scans Chrome, Chrome Beta/Canary, Brave, Arc, Edge, and Vivaldi in **9.6 ms**, automatically **ranked by `active_time` + `History` size** ("#1 Most Used").
- Lock-free **macOS APFS Copy-on-Write (`cp -c`)** cloning for SQLite DBs (`+ -wal/-shm`) and `Local Storage`/`IndexedDB` + cached `libSystem.B.dylib` `CCCrypt` symbol + single in-memory SQLite transaction + O(1) `os.replace()` atomic relaunch swap: **5,000 cookies + 20 MB History in 54.1 ms, swap in 1.6 ms**.
- True standalone `/Applications/FastChrome.app` (APFS CoW clone of `Chromium.app` at ~0 MB extra disk, compiled native arm64 Mach-O `FastChromeLauncher`, unique `CFBundleIdentifier: dev.fastchrome.browser`, stripped `Assets.car` + Dock-matched flaming `app.icns`, `FastChrome` menu bar, ad-hoc signed).
- Default **FastChrome Flames Theme** (`theme/`) toggleable in 1 click from Settings.

---

## 2. Verified Baseline Benchmarks (Apple M4 · 24 GB · macOS 26.2 · Chromium 159)

Raw data: [`benchmarks/results/latest.json`](benchmarks/results/latest.json)

| Browser | Cold Startup | DOM + JS + Canvas | 10 Tabs | 25 Tabs | 50 Tabs | 100 Tabs | Procs @ 100 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Google Chrome (stock) | 3,261 ms *(1,791 ms warm)* | 1,384 ms *(167 ms warm)* | 772 MB | 1,354 MB | 2,202 MB | **4,041 MB** | 108 |
| Ungoogled Chromium (stock) | 1,438 ms | 152 ms | 698 MB | 1,294 MB | 2,172 MB | **3,988 MB** | 107 |
| FastChrome (`default`) | 1,157 ms | 150 ms | 399 MB | 420 MB | 403 MB | **464 MB (-89%)** | 10 |
| FastChrome (`strict-iso`) | 1,186 ms | 136 ms | 390 MB | 402 MB | 406 MB | **434 MB (-89%)** | 10 |
| FastChrome (`ultra`) | **922 ms** | **100 ms** | **366 MB** | **368 MB** | **378 MB** | **422 MB (-90%)** | **9** |

---

## 3. True Remaining Frontier Optimizations for Claude's Audit

These are the remaining high-ROI frontiers we deliberately left for the next pass (not yet built):

1. **Replace the ~21 MB Python Launcher/Bridge/Governor with a ~2 MB Native Swift or Rust Binary:**
   - Cuts ~20 MB of external RAM overhead, trims ~60–100 ms off cold launch, and eliminates the macOS `"Python wants to find devices on local networks"` prompt (macOS attributes network sockets directly to **FastChrome**).
2. **Cloud-Compile a Standalone C++ Binary (`PGO + ThinLTO + -O3` + Rebased Patches) + Apple Developer ID Signing:**
   - Verify/rebase [`chromium-patches/0001..0006`](chromium-patches/) against exact upstream Chromium tag and run [`.github/workflows/build-chromium.yml`](.github/workflows/build-chromium.yml).
   - Signing with an Apple Developer ID + `com.apple.developer.web-browser.public-key-credential` entitlement unlocks **native macOS Touch ID / iCloud Keychain Passkeys** inside FastChrome and removes Gatekeeper/Keychain friction on Product Hunt.
3. **Real-World Live Web & Tab-Wake Latency Benchmark (`benchmarks/live_bench.py`):**
   - Measure real-world page load time (`loadEventEnd` + bytes transferred + RAM) with our C++ DNR blocker vs stock Chrome on top public sites, plus publish exact **hibernated tab wake latency (ms)** for full transparency.
4. **Zero-Overhead Lazy Unsaved-Form Protection:**
   - Before calling `chrome.tabs.discard(tabId)`, optionally check via a one-shot `chrome.scripting.executeScript` (never a permanent content script!) whether the tab has dirty `<input>`/`<textarea>`/`contenteditable` fields so users never lose unsaved drafts.
5. **Expand C++ DNR Ruleset (80 → ~500 Curated Heavy Domains) + Distribution Packaging:**
   - Expand `extension/turbo_rules.json` (still tiny vs Chrome's 30,000 static rule limit) and add a **Homebrew tap** (`brew install --cask faalbane/tap/fastchrome`) + GitHub Releases `.dmg` for 1-click Product Hunt installs.
6. **Direct CDP-to-Extension RAM Pressure Coupling:**
   - Currently `governor.py` purges/freezes over-budget tabs via CDP while `background.js` discards via `chrome.tabs.discard()` on timer/tab-count. Having `background.js` poll `/api/stats` (or receive an over-budget signal when `phys_mb > 768 MB`) to immediately discard the heaviest idle background tab would clamp mega-SPAs (Gmail/X/YouTube) even faster when only 2–4 tabs are open!
