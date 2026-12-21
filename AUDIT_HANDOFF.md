# FastChrome v0.4.0 — Engineering Audit Handoff (Ready for Claude)

FastChrome is already built, unit-tested (10/10 passing), empirically benchmarked up to **100 tabs** + **live public websites**, and installed as a standalone single-Dock-icon macOS app (`/Applications/FastChrome.app`).

This handoff documents everything already completed and verified through **v0.4.0**, so you can jump straight into the **3 remaining external/native frontiers** without repeating solved work.

---

## 1. Completed & Verified Through v0.4.0

1. **Binary-Audited Chromium 159 Flag Stack (`fastchrome/profiles.py`):**
   - Verified every feature flag against the actual `/Applications/Chromium.app` binary (zero dead flags).
   - Ablation-tested and removed legacy GPU flags (`--use-angle=metal`, `--enable-oop-rasterization`, `--enable-zero-copy`) that fought Chromium 159's native Apple Metal **`SkiaGraphite`** (fixing a 3.3× speed regression and +323 ms startup penalty), plus removed `--js-flags`, `V8VmFuture`, and `--enable-low-end-device-mode`.
   - Kept **full per-origin Site Isolation ON by default** (`434 MB` / `-89%` at 100 tabs, zero security tradeoff).
   - Enabled lightweight DNS prefetch + TLS preconnect (`network_prediction_options: 0`) while keeping heavy `Prerender2` / `NoStatePrefetch` / `SpeculationRulesPrefetch` / `BackForwardCache` / `SpareRendererForSitePerProcess` disabled.
   - Pre-seeded **Google Search** in the omnibox (overriding Ungoogled Chromium's `"No Search"` default).

2. **Adaptive Auto-Turbo O(1) Memory Engine (`extension/` + `fastchrome/governor.py`):**
   - Native MV3 `chrome.tabs.discard()` LRU hibernation with adaptive hot-tab cap (4 → 3 at 15+ tabs → 2 at 40+ tabs).
   - **Direct kernel RAM-pressure coupling:** `background.js` polls `/api/stats` (<1 ms) and clamps hot-tab cap to 1 (sleeping bloated idle mega-SPAs like Gmail/YouTube/X) whenever live physical RAM exceeds `768 MB`.
   - **Zero-overhead lazy unsaved-form protection:** One-shot `chrome.scripting.executeScript` runs *only* right before discarding a candidate tab (zero permanent content script, 0 ms page-load overhead) so users never lose unsaved form/draft input.
   - **200-rule native C++ `declarativeNetRequest` tracker/ad blocker** (`extension/turbo_rules.json`, 54 KB).
   - Minimal **Auto Turbo** toolbar HUD (`extension/popup.html`) showing live kernel **RAM (MB)**, Active vs. Sleeping tabs, 1-click site whitelist, and `Settings & Import from Chrome`.

3. **54 ms APFS CoW Chrome/Brave/Arc/Edge Importer & Standalone macOS App (`importer.py`, `bridge.py`, `cli.py`):**
   - Auto-scans all Chromium-family profiles in **9.6 ms**, ranked automatically by `active_time` + `History` activity (`#1 Most Used`).
   - Lock-free macOS APFS CoW (`cp -c`) cloning of SQLite DBs (`+ -wal/-shm`) & web storage + cached Apple `CommonCrypto` (`CCCrypt`) symbol + single in-memory transaction + O(1) `os.replace()` swap (**5,000 cookies + 20 MB History in 54.1 ms, swap in 1.6 ms**).
   - True standalone `/Applications/FastChrome.app` (APFS CoW clone of `Chromium.app` at ~0 MB extra disk, compiled native arm64 C Mach-O `FastChromeLauncher`, unique `CFBundleIdentifier: dev.fastchrome.browser`, stripped `Assets.car`, Dock-matched flaming `app.icns`, `FastChrome` menu bar, ad-hoc signed).
   - Default stylized **FastChrome Flames Theme** (`theme/`) toggleable in 1 click from Settings.

---

## 2. Verified Benchmarks (Apple M4 · 24 GB · macOS 26.2 · Chromium 159)

### 100-Tab Multi-Origin Scaling (`benchmarks/results/latest.json`)
| Browser | Cold Startup | DOM + JS + Canvas | 10 Tabs | 25 Tabs | 50 Tabs | 100 Tabs | Procs @ 100 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Google Chrome (stock) | 3,261 ms *(1,791 ms warm)* | 1,384 ms *(167 ms warm)* | 772 MB | 1,354 MB | 2,202 MB | **4,041 MB** | 108 |
| Ungoogled Chromium (stock) | 1,438 ms | 152 ms | 698 MB | 1,294 MB | 2,172 MB | **3,988 MB** | 107 |
| FastChrome (`default`) | 1,157 ms | 150 ms | 399 MB | 420 MB | 403 MB | **464 MB (-89%)** | 10 |
| FastChrome (`strict-iso`) | 1,186 ms | 136 ms | 390 MB | 402 MB | 406 MB | **434 MB (-89%)** | 10 |
| FastChrome (`ultra`) | **922 ms** | **100 ms** | **366 MB** | **368 MB** | **378 MB** | **422 MB (-90%)** | **9** |

### Live Public Websites & Wake Latency (`benchmarks/results/live_web.json`)
- **The Verge:** Chrome timed out at `>20,124 ms` vs. FastChrome **`665 ms` interactive / `4,969 ms` load (>4× faster)**.
- **Wikipedia:** Chrome `1,486 ms` (`1,275 ms` interactive) vs. FastChrome **`383 ms` (`156 ms` interactive, 3.9× faster)**.
- **MDN Docs:** Chrome `185 ms` interactive vs. FastChrome **`121 ms` interactive (-35%)**.
- **Single-tab post-nav RAM:** Chrome `946.7 MB` (14 procs) vs. FastChrome **`713.1 MB` (-25%, 10 procs)**.
- **Hibernated Tab Wake Latency:** **`235.5 ms` median** (`189.8–273.4 ms`).

---

## 3. Remaining 3 Frontiers for Claude's Audit & Product Hunt Release

1. **Native Swift or Rust Replacement for the ~21 MB Python Launcher/Bridge/Governor:**
   - Rewriting `fastchrome/{cli,bridge,governor,memory,importer}.py` into a single tiny static Swift/Rust binary drops ~20 MB external RAM, shaves ~60–100 ms off cold launch, removes the Python dependency completely, and eliminates the macOS `"Python wants to find devices on local networks"` attribution prompt.
2. **Cloud-Compiled Custom C++ Chromium Binary (`PGO + ThinLTO + -O3`):**
   - Local laptop only has ~2.6 GB free disk (full Chromium build needs ~120 GB).
   - Rebase [`chromium-patches/0001..0006`](chromium-patches/) against exact upstream Chromium tag and run [`.github/workflows/build-chromium.yml`](.github/workflows/build-chromium.yml) on a cloud runner to compile a standalone FastChrome C++ binary with `ThinLTO + PGO + -O3` and 1s `PartitionAlloc` reclamation baked straight into C++.
3. **Apple Developer ID Signing, Notarization & 1-Click Distribution (Optional for Product Hunt):**
   - Signing & notarizing the `.dmg` with an Apple Developer ID (\$99/yr, still 100% free/open-source outside the Mac App Store) + adding the `com.apple.developer.web-browser.public-key-credential` entitlement unlocks **native macOS Touch ID / iCloud Keychain Passkeys**, eliminates Gatekeeper warnings, and pairs cleanly with a Homebrew Cask (`brew install --cask faalbane/tap/fastchrome`) + tip jar link in `README.md`.
