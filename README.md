<div align="center">

<img src="assets/fastchrome-logo.png" alt="FastChrome Logo" width="180" />

# 🔥 FastChrome

**Open-source Chromium engineered for insane speed, full Site Isolation, and O(1) infinite-tab memory efficiency.**  
*Open 100+ tabs without crashing your laptop — **89–90% less RAM** and **faster than both Google Chrome and stock Chromium**.*

[![License: MIT](https://img.shields.io/badge/License-MIT-10b981.svg)](LICENSE)
[![Engine: Chromium 159](https://img.shields.io/badge/Chromium-159-f59e0b.svg)](#benchmarks-google-chrome-vs-fastchrome)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-06b6d4.svg)](#quick-start)
[![Buy Me a Coffee](https://img.shields.io/badge/☕_Tip_Jar-Buy_Me_a_Coffee-ff813f.svg)](#support-fastchrome-☕)

</div>

---

## Why FastChrome?

Stock Google Chrome spawns a new OS process for almost every origin you open and keeps dozens of background DOM trees, decoded images, BackForwardCache snapshots, spare renderers, and Google background services hot in RAM. Open 100 tabs and Chrome burns **4+ GB of physical RAM (11–12 GB RSS) across 108 processes**.

**FastChrome v0.3.0** runs at **maximum speed + maximum memory efficiency out of the box** (with zero setup and **full Site Isolation preserved by default**):

- **O(1) Infinite-Tab Memory Engine:** Native MV3 `chrome.tabs.discard()` LRU hibernation + concurrent non-blocking CDP OOM Shield keeps your active hot tabs instant while automatically hibernating idle background tabs—so **100 tabs uses ~422–464 MB instead of 4,041 MB**.
- **Full Site Isolation Kept ON by Default:** Our v0.3.0 ablation proved FastChrome hits **434 MB (-89%) at 100 tabs** *without* disabling Chromium's per-origin Site Isolation (`--process-per-site` is no longer needed!).
- **Ablation-Verified Chromium 159 Speed Stack:** Uses Chromium 159's native Apple Metal **`SkiaGraphite`** + **`BoostRenderProcessForLoading`** + **`ParallelDownloading`** + **`ZstdContentEncoding`** + **`MemoryPurgeInBackground`** + **`V8FlushCodeBasedOnTabVisibility`** + **`CompressParkableStrings`** (all verified present in the Chromium 159 binary; every placebo or regressing legacy flag was stripped via empirical ablation).
- **200-Rule Native C++ Tracker/Ad Turbo Blocker:** Runs natively inside Chromium's C++ `declarativeNetRequest` engine (zero JS overhead per request) to strip major ad-tech, analytics, and session-replay bloat before it burns CPU or RAM.
- **Direct RAM-Pressure Shield + Lazy Unsaved-Form Protection:** Reads live kernel physical RAM in <1 ms to sleep bloated idle mega-SPAs (Gmail/YouTube/X) whenever total RAM crosses budget—while running a zero-overhead lazy check right before sleep so you never lose unsaved form drafts.
- **Google Search in Address Bar Out of the Box:** Overrides Ungoogled Chromium's `"No Search"` default with Google Search (with live suggestions) while letting you switch search engines anytime in `chrome://settings/search`.
- **Auto-Detected First-Run Browser Importer & In-Browser Settings:** On first open, FastChrome automatically scans all installed Chrome, Chrome Beta/Canary, Brave, Arc, Edge, and Vivaldi profiles and lets you **1-click import Bookmarks, History, Local Storage & Login Cookies** (using official macOS Keychain consent + native Apple `CommonCrypto`) with an atomic zero-corruption relaunch. Reopen anytime from the 🔥 toolbar popup → **⚙️ Settings & Import from Chrome**.
- **🔥 Built-In Flames Theme (Default, Easily Toggleable):** Ships with a sleek, lightweight obsidian-and-flames browser theme ([`theme/`](theme/)) enabled by default—toggle it on/off in 1 click from FastChrome Settings or swap to any theme in `chrome://settings/appearance`.
- **In-Browser 1-Click Mode Switcher:** Click the 🔥 FastChrome toolbar icon anytime to toggle **Max (Default)** / **Ultra** / **Multi**, whitelist any site, or hibernate all inactive tabs with zero restart.

---

## Benchmarks: Google Chrome vs. FastChrome

Executed head-to-head on an **Apple M4 (24 GB RAM, macOS 26.2)** on the **exact same Chromium 159 milestone**, using fresh isolated profiles and a reproducible local multi-origin SPA workload (`app-01.localhost` … `app-100.localhost` — each tab is a distinct origin with 900+ DOM nodes, an 800×400 Canvas, ~6 MB JS state, and a live 1s ticker).

Memory is measured directly from the macOS kernel via `libproc` (`proc_pid_rusage` → `ri_phys_footprint`, matching Activity Monitor's **Memory** column) summed across the **entire browser process tree**.

| Browser (Chromium 159) | Cold Startup | DOM + JS + Canvas | 10 Tabs | 25 Tabs | 50 Tabs | **100 Tabs** | **Processes @ 100** |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Google Chrome (stock)** | 3,261 ms *(1,791 ms warm)* | 1,384 ms *(167 ms warm)* | 772 MB | 1,354 MB | 2,202 MB | **4,041 MB** *(11.0 GB RSS)* | 108 (103 renderers) |
| **Ungoogled Chromium (stock)** | 1,438 ms | 152 ms | 698 MB *(-10%)* | 1,294 MB *(-4%)* | 2,172 MB *(-1%)* | **3,988 MB** *(-1%)* | 107 (103 renderers) |
| **🔥 FastChrome (`default`)** | **1,157 ms** | **150 ms** *(Canvas 5.9 ms)* | **399 MB** *(-48%)* | **420 MB** *(-69%)* | **403 MB** *(-82%)* | **464 MB** *(**-89%**)* | **10** *(**-91%**)* |
| **🔥 FastChrome (`strict-iso`)** | **1,186 ms** | **136 ms** | **390 MB** *(-49%)* | **402 MB** *(-70%)* | **406 MB** *(-82%)* | **434 MB** *(**-89%**)* | **10** *(**-91%**)* |
| **🔥 FastChrome (`ultra`)** | **922 ms** | **100 ms** *(DOM 52 ms, JS 31 ms)* | **366 MB** *(-53%)* | **368 MB** *(-73%)* | **378 MB** *(-83%)* | **422 MB** *(**-90%**)* | **9** *(**-92%**)* |

<p align="center">
  <img src="benchmarks/results/memory_benchmark.svg" alt="FastChrome vs Chrome Memory Benchmark Chart" />
</p>

<p align="center">
  <img src="benchmarks/results/speed_benchmark.svg" alt="FastChrome vs Chrome Speed & Process Count Chart" />
</p>

> **Verify it yourself:**
> ```bash
> python3 benchmarks/bench.py --tabs 10,25,50,100
> python3 benchmarks/live_bench.py
> ```
> Raw JSON results: [`benchmarks/results/latest.json`](benchmarks/results/latest.json) · [`benchmarks/results/live_web.json`](benchmarks/results/live_web.json)

### Live Public Web & Tab-Wake Latency (`benchmarks/live_bench.py`)

| Metric | Google Chrome (stock) | 🔥 FastChrome v0.4.0 |
|---|---:|---:|
| **The Verge** *(ad-heavy news)* | >20,124 ms *(timeout)* | **665 ms interactive / 4,969 ms load (>4× faster)** |
| **Wikipedia** | 1,275 ms interactive / 1,486 ms load | **156 ms interactive / 383 ms load (3.9× faster)** |
| **MDN Docs** | 185 ms interactive | **121 ms interactive (-35%)** |
| **Post-navigation Physical RAM** | 947 MB *(14 procs)* | **713 MB (-25%, 10 procs)** |
| **Hibernated Tab Wake Latency** | — | **235.5 ms median** *(~0.23s)* |

---

## Quick Start

### 1. Install Open-Source Chromium Engine (macOS)

```bash
brew install --cask ungoogled-chromium
xattr -dr com.apple.quarantine /Applications/Chromium.app
```

*(On Linux, install `ungoogled-chromium` or `chromium` via your package manager.)*

### 2. Clone & Install Native `FastChrome.app`

```bash
git clone https://github.com/faalbane/fastchrome.git
cd fastchrome
./install.sh
```

This installs **`~/Applications/FastChrome.app`** (with the Dock-matched flaming Chrome squircle icon) so you can launch FastChrome straight from Spotlight, Launchpad, or the Dock.

### 3. Import Your Chrome Bookmarks, History & Login Cookies (Optional)

Don't want to log into everything again? Migrate your existing Google Chrome profile in one command:

```bash
# List your Chrome profiles (Default, Profile 1, etc.)
./bin/fastchrome import-chrome --list

# Import bookmarks, history, favicons, local storage & login cookies
# (macOS will show its native Keychain authorization prompt; close FastChrome first)
./bin/fastchrome import-chrome --from-profile "Default" --cookies
```

### 4. Launch from Terminal (Optional)

```bash
./bin/fastchrome launch                 # Default: Max Speed + O(1) Memory + Full Site Isolation
./bin/fastchrome launch --profile ultra # Ultra-low RAM preset (sub-425 MB at 100 tabs)
./bin/fastchrome launch --no-blocker    # Disable built-in C++ tracker/ad blocker
```

**Smart Tab Protection:** FastChrome **never** hibernates your active tab, pinned tabs, tabs playing audio/video/calls, or any domain you click **"Keep This Site Awake"** on in the 🔥 toolbar popup.

---

## Custom C++ Chromium Fork & Cloud Build

Want to compile a standalone C++ FastChrome binary from upstream Chromium source with `ThinLTO + PGO + -O3` and our 6 C++ patches (`SpareRenderer=OFF`, `BackForwardCache=OFF`, aggressive Memory Saver defaults, 1s `PartitionAlloc` reclaimer, 5s background timer throttling, `-O3`)?

- **C++ Patches:** [`chromium-patches/`](chromium-patches/)
- **GN Build Configs:** [`build/args.macos-arm64.gn`](build/args.macos-arm64.gn), [`build/args.linux-x64.gn`](build/args.linux-x64.gn)
- **GitHub Actions Cloud Builder:** [`.github/workflows/build-chromium.yml`](.github/workflows/build-chromium.yml)

---

## Support FastChrome ☕

FastChrome is 100% free and open source under the MIT License. If it saved your laptop from taking off into orbit, drop a coffee in the tip jar:

> **☕ Tip Jar:** *(Add your Buy Me a Coffee / Ko-fi / GitHub Sponsors link here before Product Hunt launch!)*

---

<div align="center">
<sub>FastChrome is an independent open-source project built on Chromium and is not affiliated with, sponsored by, or endorsed by Google LLC.</sub>
</div>
