# FastChrome — Technical Audit & Optimization Handoff (for Claude)

Welcome! This document summarizes FastChrome's current architecture, verified baseline benchmarks on Apple M4 (Chromium 159), known bottlenecks, and the highest-ROI opportunities to push FastChrome even faster before Product Hunt launch.

---

## 1. Current Verified Baseline (Apple M4, 24 GB RAM, Chromium 159)

Full raw results: [`benchmarks/results/latest.json`](benchmarks/results/latest.json)

| Browser | Cold Startup | DOM + JS + Canvas | 10 Tabs Phys | 25 Tabs Phys | 50 Tabs Phys | 100 Tabs Phys | Procs @ 100 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Google Chrome (stock) | 1,791 ms | 167.4 ms | 836.9 MB | 1,399.5 MB | 2,219.6 MB | **4,001.2 MB** | 108 |
| Ungoogled Chromium (stock) | 1,123 ms | 99.0 ms | 736.3 MB | 1,327.2 MB | 2,202.7 MB | **3,983.5 MB** | 107 |
| FastChrome (`turbo`) | 1,269 ms | 119.6 ms | 431.0 MB | 462.2 MB | 462.9 MB | **499.3 MB** | 11 |
| FastChrome (`ultra`) | 1,559 ms | 176.8 ms | 356.1 MB | 343.0 MB | 408.2 MB | **379.3 MB** | 9 |

---

## 2. Repository Map

- `fastchrome/profiles.py` — Flag profiles (`turbo`, `ultra`, `ludicrous`), `Default/Preferences` seeding, binary discovery.
- `fastchrome/governor.py` — Concurrent non-blocking CDP Memory Governor (`Page.setWebLifecycleState("frozen")`, `Memory.forciblyPurgeJavaScriptMemory`, `Memory.simulatePressureNotification`).
- `fastchrome/memory.py` — Direct macOS `libproc` (`proc_pid_rusage` → `ri_phys_footprint`) and Linux `/proc/<pid>/smaps_rollup` (`Pss:`) full-process-tree measurement.
- `fastchrome/cdp.py` — Zero-dependency pure-Python RFC 6455 WebSocket + CDP JSON-RPC client.
- `fastchrome/cli.py` + `bin/fastchrome` — CLI (`launch`, `install-app`, `bench`, `doctor`).
- `extension/` — MV3 Turbo Engine (`chrome.tabs.discard` LRU hibernator + native C++ `declarativeNetRequest` tracker/ad-tech blocker + dark HUD popup).
- `chromium-patches/` & `build/` — 6 C++ patches + `args.macos-arm64.gn` / `args.linux-x64.gn` + GitHub Actions cloud build workflow.
- `benchmarks/` — Deterministic multi-origin (`app-XX.localhost`) benchmark harness + pure-Python SVG chart generator.

---

## 3. Top High-ROI Targets for Claude's Audit

### Target A — Close the 20 ms Startup & Foreground Gap vs. Stock Ungoogled Chromium (`119.6 ms` vs `99.0 ms`)
- Notice **Ungoogled Chromium (stock)** scored `99.0 ms` (startup `1,123 ms`) while **FastChrome (`turbo`)** scored `119.6 ms` (startup `1,269 ms`).
- **Hypotheses to A/B test:**
  1. Loading the unpacked MV3 extension (`--load-extension` + `--enable-unsafe-extension-debugging`) initializes the service worker and compiles `turbo_rules.json` right during page #1 load. Try deferring non-essential startup work in `extension/background.js` (e.g., avoid `chrome.storage.local.set` and `fetch(config.json)` synchronously on cold boot; only run `updateBadge()` after `idle`).
  2. Test individual flags in `fastchrome/profiles.py` (`--enable-oop-rasterization`, `--enable-zero-copy`, `--use-angle=metal`, `--js-flags=--max-old-space-size=512`, `--process-per-site`) in an automated ablation benchmark (`benchmarks/ablation.py`) to keep ONLY flags that measurably improve speed or RAM and drop any that regress startup/DOM latency!
  3. Notice in `ultra` mode, `--enable-low-end-device-mode` slowed foreground speed from `119.6 ms` → `176.8 ms` (Canvas went from `12.9 ms` → `31.3 ms`). Evaluate whether `ultra` can achieve sub-380 MB RAM *without* `--enable-low-end-device-mode` (e.g., relying purely on `hot_tab_limit=3`, `renderer_process_limit=3`, and tight V8/cache caps) so even `ultra` stays blazing fast!

### Target B — Expand Native C++ DNR Blocker Ruleset & Add a Real-World Web Page Load Benchmark
- `extension/turbo_rules.json` currently blocks 24 top ad-tech/analytics domains. Expanding to a curated top-500 lightweight ruleset (still well under Chrome's 30,000 static DNR rule limit) will dramatically accelerate real-world sites (news, SaaS, docs).
- Add a `--live` mode to `benchmarks/bench.py` measuring real-world page load (`loadEventEnd` + transfer bytes + RAM) on popular public websites with & without the C++ DNR blocker.

### Target C — Tab-Restore UX & Form-Input Protection
- Currently `extension/background.js` protects active, pinned, audible, and whitelisted tabs.
- Adding an ultra-lightweight optional content-script check (or `chrome.scripting.executeScript` right before discarding a candidate) to skip tabs with dirty `<input>`/`<textarea>`/`contenteditable` fields prevents ever losing unsaved text!
- Also measure and publish **hibernated tab wake latency** in `benchmarks/bench.py` for full transparency.

### Target D — Zero-Overhead Native Governor (Optional Rust/C/Swift Daemon or Pure-Extension Mode)
- Right now the Python governor uses ~21 MB physical RAM (`fastchrome/cli.py doctor` self-probe).
- Rewriting the CDP OOM Shield daemon in a tiny static C/Swift/Rust binary (~2 MB RAM, <5 ms startup) or moving `Memory.simulatePressureNotification` telemetry into an optional background flag would cut total footprint even further and simplify packaging for macOS `.dmg` / Homebrew formula distribution!

### Target E — Verify & Rebase C++ Patches Against Live Chromium Tag
- `chromium-patches/0001..0006` have approximate line offsets and should be verified/rebased against exact upstream `159.0.8154.112` (or latest stable Chromium tag) when running `.github/workflows/build-chromium.yml`.

### Target F — Product Hunt Polish
- Add a real-time macOS menu bar widget or cleaner `FastChrome.app` first-launch onboarding check (auto-prompting `brew install --cask ungoogled-chromium` via `osascript` dialog if `/Applications/Chromium.app` isn't installed yet).
- Add a Homebrew tap (`brew install faalbane/tap/fastchrome`) + GitHub Releases `.dmg` so Product Hunt visitors have a 1-click install!
