<div align="center">

<img src="assets/fastchrome-logo.png" alt="FastChrome Logo" width="180" />

# 🔥 FastChrome

**Open-source Chromium engineered for insane speed and O(1) infinite-tab memory efficiency.**  
*Open 100+ tabs without crashing your laptop — up to **91% less RAM** and **1.4× faster** than stock Google Chrome.*

[![License: MIT](https://img.shields.io/badge/License-MIT-10b981.svg)](LICENSE)
[![Engine: Chromium 159](https://img.shields.io/badge/Chromium-159-f59e0b.svg)](#benchmarks-google-chrome-vs-fastchrome)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-06b6d4.svg)](#quick-start)
[![Buy Me a Coffee](https://img.shields.io/badge/☕_Tip_Jar-Buy_Me_a_Coffee-ff813f.svg)](#support-fastchrome-☕)

</div>

---

## Why FastChrome?

Stock Google Chrome spawns a new OS process for almost every origin you open and keeps dozens of background DOM trees, decoded images, BackForwardCache snapshots, spare renderers, and Google background services hot in RAM. Open 100 tabs and Chrome eats **4+ GB of physical RAM (12+ GB RSS) across 108 processes**—turning laptops into jet engines.

**FastChrome** fixes this at every layer of the stack:

- **O(1) Infinite-Tab Memory Engine:** A native MV3 Tab Hibernator (`chrome.tabs.discard`) + non-blocking concurrent CDP Memory Governor keeps your active hot tabs instant while automatically hibernating the idle LRU tail—so **100 tabs uses virtually the same RAM as 10 tabs**.
- **Hardware-Accelerated Turbo Pipeline:** Forces Apple Metal (`--use-angle=metal`), zero-copy GPU rasterization, out-of-process rasterization, accelerated 2D canvas, HTTP/3 QUIC, and aggressive background timer throttling so foreground tabs get 100% of your CPU and GPU.
- **Built-In Native C++ Tracker/Ad Turbo Blocker:** Uses Chromium's MV3 `declarativeNetRequest` engine (runs in C++ on the network thread, zero JS overhead) to block major ad-tech, analytics, and session-replay scripts before they ever burn CPU or RAM.
- **Zero Google Bloat:** Built on open-source **Ungoogled Chromium** with Google telemetry, Component Updater, Media Router/Cast polling, spare renderers, BFCache bloat, and on-device Optimization Guide ML downloads completely stripped.
- **True C++ Patchset & Cloud Build Pipeline:** Includes 6 Chromium C++ patches + `args.gn` configs (`ThinLTO` + `PGO` + `-O3`) and a GitHub Actions workflow to compile custom native binaries in the cloud.

---

## Benchmarks: Google Chrome vs. FastChrome

All benchmarks were executed head-to-head on the **same Apple M4 (24 GB RAM)** machine, on the **exact same Chromium 159 milestone**, using fresh isolated profiles and a reproducible local multi-origin SPA workload (`app-01.localhost` … `app-100.localhost` — each tab has its own distinct origin, 900+ DOM nodes, an 800×400 HTML5 Canvas, ~6 MB JS state, and a live 1s ticker).

Memory is measured directly from the macOS kernel via `libproc` (`proc_pid_rusage` → `ri_phys_footprint`, matching Activity Monitor's **Memory** column) summed across the **entire browser process tree**.

| Browser (Chromium 159) | Cold Startup | DOM + JS + Canvas | 10 Tabs | 25 Tabs | 50 Tabs | **100 Tabs** | **Processes @ 100 Tabs** |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Google Chrome (stock)** | 1,791 ms | 167 ms | 837 MB | 1,400 MB | 2,220 MB | **4,001 MB** *(12.4 GB RSS)* | 108 procs (103 renderers) |
| **Ungoogled Chromium (stock)** | 1,123 ms | 99 ms | 736 MB *(-12%)* | 1,327 MB *(-5%)* | 2,203 MB *(-1%)* | **3,984 MB** *(-0%)* | 107 procs (103 renderers) |
| **🔥 FastChrome (`turbo`)** | **1,269 ms** *(-29%)* | **120 ms** *(1.40× faster)* | **431 MB** *(-49%)* | **462 MB** *(-67%)* | **463 MB** *(-79%)* | **499 MB** *(**-88%**)* | **11 procs** *(**-90%**)* |
| **🔥 FastChrome (`ultra`)** | **1,559 ms** *(-13%)* | 177 ms | **356 MB** *(-57%)* | **343 MB** *(-75%)* | **408 MB** *(-82%)* | **379 MB** *(**-91%**)* | **9 procs** *(**-92%**)* |

<p align="center">
  <img src="benchmarks/results/memory_benchmark.svg" alt="FastChrome vs Chrome Memory Benchmark Chart" />
</p>

<p align="center">
  <img src="benchmarks/results/speed_benchmark.svg" alt="FastChrome vs Chrome Speed & Process Count Chart" />
</p>

> **Verify it yourself in one command:**
> ```bash
> python3 benchmarks/bench.py --tabs 10,25,50,100
> ```
> Raw JSON data is stored in [`benchmarks/results/latest.json`](benchmarks/results/latest.json).

---

## Quick Start

### 1. Install Open-Source Chromium Engine

**macOS (Homebrew):**
```bash
brew install --cask ungoogled-chromium
xattr -dr com.apple.quarantine /Applications/Chromium.app
```

**Linux:**
Install `ungoogled-chromium` or `chromium` via your package manager (`apt`, `pacman`, `flatpak`).

### 2. Clone & Launch FastChrome (Zero Dependencies!)

```bash
git clone https://github.com/faalbane/fastchrome.git
cd fastchrome

# Verify your setup
./bin/fastchrome doctor

# Launch FastChrome with the default Turbo engine
./bin/fastchrome launch

# Or go full Ultra mode (sub-400 MB at 100 tabs!)
./bin/fastchrome launch --profile ultra
```

### 3. Install Native macOS `FastChrome.app` (Dock & Spotlight)

```bash
./bin/fastchrome install-app --profile turbo
```

This creates **`~/Applications/FastChrome.app`** complete with the flaming FastChrome icon so you can launch it from Spotlight, Launchpad, or pin it right to your Dock.

---

## Profiles & CLI Options

| Profile | Best For | Hot Tabs in RAM | Renderer Cap | Idle Hibernate | Soft RAM Shield |
|---|---|---:|---:|---:|---:|
| **`turbo`** *(default)* | Everyday blazing speed + O(1) memory | 5 | 5 | 90s | 1,024 MB |
| **`ultra`** | 100+ tab hoarders & 8 GB laptops | 3 | 3 | 20s | 512 MB |
| **`ludicrous`** | Heavy multitasking with max headroom | 8 | 8 | 180s | 2,048 MB |

Custom overrides:
```bash
./bin/fastchrome launch --profile turbo --hot-tabs 8 --ram-limit 1536 --idle-sec 120
./bin/fastchrome launch --strict-isolation   # Keep full per-origin site isolation (no --process-per-site)
./bin/fastchrome launch --no-blocker         # Disable built-in C++ tracker/ad blocker
```

**Smart Tab Protection:** FastChrome **never** hibernates your active tab, pinned tabs, tabs playing audio/video/calls, or any domain you click **"Keep This Site Awake"** on in the FastChrome toolbar popup.

---

## Custom C++ Chromium Fork & Cloud Build

Want to compile a standalone C++ FastChrome binary from Chromium source with our patches (`ThinLTO` + `PGO` + `-O3` + 1s `PartitionAlloc` reclaimer + 5s background timer throttling + zero spare renderer / zero BFCache)?

- **C++ Patches:** [`chromium-patches/`](chromium-patches/)
- **GN Build Configs:** [`build/args.macos-arm64.gn`](build/args.macos-arm64.gn), [`build/args.linux-x64.gn`](build/args.linux-x64.gn)
- **GitHub Actions Cloud Builder:** [`.github/workflows/build-chromium.yml`](.github/workflows/build-chromium.yml) (trigger via **Actions → Build Custom FastChrome Chromium → Run workflow** so you don't need 120 GB of local disk space).

---

## Transparency & Security Tradeoffs

We believe in honest performance engineering:
- **Process consolidation (`--process-per-site` + `--renderer-process-limit`):** Consolidates renderers into a bounded pool to eliminate 100-process memory blowups while keeping Chromium's process sandbox active. If your threat model requires strict per-origin process isolation for every tab, pass `--strict-isolation` — you still get massive savings from native tab hibernation, BFCache removal, and the OOM Shield.
- **Tab reload on wake:** Hibernated tabs use 0 MB of renderer RAM and restore automatically on click (with scroll position & history preserved by Chromium). Keep live dashboards/chat apps awake via pinned tabs or the 1-click site whitelist.

---

## Support FastChrome ☕

FastChrome is 100% free and open source under the MIT License. If it saved your laptop from taking off into orbit, consider dropping a coffee in the tip jar:

> **☕ Tip Jar:** *(Add your Buy Me a Coffee / Ko-fi / GitHub Sponsors link here before Product Hunt launch!)*

---

<div align="center">
<sub>FastChrome is an independent open-source project built on Chromium and is not affiliated with, sponsored by, or endorsed by Google LLC.</sub>
</div>
