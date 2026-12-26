<div align="center">

<img src="assets/fastchrome-logo.png" alt="" width="128" />

# FastChrome

**30 open tabs in 300 MB. The next best of the ten Mac browsers we tested needs 1,080 MB.**

<a href="https://github.com/faalbane/fastchrome/releases/latest/download/FastChrome-arm64.dmg"><img src="assets/download.svg" alt="Download FastChrome for Mac" height="72" /></a>
&nbsp;
<a href="https://buymeacoffee.com/faalbane"><img src="assets/coffee.svg" alt="Buy me a coffee" height="72" /></a>

Free and open source · [Website](https://faalbane.github.io/fastchrome/) · [Homebrew and other ways to install](#install)

</div>

---

<p align="center">
  <img src="benchmarks/results/memory_benchmark.svg" alt="Memory by number of open tabs. At 100 tabs Google Chrome uses 3,850 MB and FastChrome 403 MB." width="760" />
</p>

## What you get

- **Low memory at any number of tabs.** FastChrome is Chromium that puts unused tabs to sleep. The ones you used last stay awake. The rest wake when you click them.
- **Sleep that doesn't lose your work.** FastChrome looks inside a tab before putting it to sleep, and leaves it alone if there is [something to lose](#which-tabs-sleep).
- **A built-in blocker** for about 200 trackers and ad networks. It never blocks a site you visit yourself.
- **Your things from Chrome.** Bring over bookmarks, history and logins from Chrome, Brave, Arc, Edge or Vivaldi with one click.
- **Nothing running next to it.** No background helper, no local server, no open ports. FastChrome's own part is a 750 KB program that prepares your profile, turns into the browser, and is gone.

## The numbers

### Against other browsers

Ten browsers with their default settings, driven with real keystrokes and clicks on GitHub's Macs on 22 December 2026. Memory is with 30 tabs open, two and a half minutes after the last one opened.

| | Memory, 30 tabs | Switch tabs | New tab and page | Go to a favourite site | Click a link | Load an article |
|---|---:|---:|---:|---:|---:|---:|
| **FastChrome** | **299 MB** | 30 ms | 265 ms | 51 ms | 257 ms | 852 ms |
| Safari | 1,080 MB | 198 ms | 1,279 ms | 432 ms | 251 ms | 1,125 ms |
| Edge | 1,281 MB | 32 ms | 250 ms | 58 ms | 269 ms | 746 ms |
| Chrome | 1,349 MB | 35 ms | 428 ms | 53 ms | 247 ms | 762 ms |
| Helium | 1,373 MB | 37 ms | 269 ms | 285 ms | 278 ms | 905 ms |
| Brave | 1,374 MB | 92 ms | 282 ms | 278 ms | 275 ms | 768 ms |
| Firefox | 1,962 MB | – | – | – | – | 1,156 ms |
| Opera | 2,305 MB | 260 ms | 608 ms | 386 ms | 323 ms | 1,158 ms |
| LibreWolf | 2,423 MB | 35 ms | 229 ms | – | 255 ms | 757 ms |
| DuckDuckGo | 3,040 MB | 62 ms | 822 ms | 649 ms | 313 ms | 1,402 ms |

- **Memory** is where FastChrome is far ahead, because it puts tabs to sleep after two minutes. Edge and others can do that too, but wait longer than this test. With one tab, FastChrome and Safari both use about 160 MB. Right after opening ten tabs, before any sleep, Safari uses less: 449 MB against 508.
- **Going back to a sleeping tab** loads its page again. Here that took 0.2 to 0.3 s, against 0.1 to 0.2 s in Chrome and Safari, which still had it. On the internet it is as quick as your connection to that site.
- **Speed:** no browser won everything. FastChrome is level with the quickest at switching tabs, clicking a link and going to a favourite site, and opens a page in a new tab sooner than Chrome.
- **Loading a page** is where it is behind: Edge, LibreWolf, Chrome and Brave were 10 to 12% quicker. Part of that is our blocker, which looks at every request even on a page like this one with nothing to block. On pages full of trackers it pays off: with it the BBC's home page finished in 0.4 s instead of 2.0, The Verge in 1.0 s instead of 2.5 and The Guardian in 0.7 s instead of 1.1. Four other sites showed [no clear difference](docs/ENGINE.md#what-the-blocker-costs-and-what-it-saves).
- **Launch** varied too much on these machines to rank. On an M4 Mac, launch to finished page took FastChrome 0.92 s, Chrome 0.96 s and plain Chromium 0.86 s.
- **Speedometer 3.1** scores were level with Chrome, Edge, Brave and Helium. It is the same engine.

These are virtual M1 Macs with 7 GB and no graphics chip, so the times are longer than on yours, and probably more so for some browsers than others. Firefox ignores keys until you accept its terms, which a test shouldn't do for you. LibreWolf suggests sites you have visited but doesn't fill in their address.

### With more tabs

An Apple M4 with 24 GB on macOS 26.2, Chrome 159.0.8154.108 and Chromium 159.0.8154.112, on 21 December 2026, read 2 minutes 20 seconds after the last tab opened.

| Open tabs | 1 | 10 | 25 | 50 | 100 |
|---|---:|---:|---:|---:|---:|
| Google Chrome | 273 MB | 618 MB | 1,142 MB | 2,048 MB | 3,850 MB |
| Chromium | 228 MB | 575 MB | 1,099 MB | 1,966 MB | 3,812 MB |
| **FastChrome** | 216 MB | 357 MB | 370 MB | 385 MB | 403 MB |
| **FastChrome** `ultra` | 211 MB | 225 MB | 234 MB | 247 MB | 266 MB |

`ultra` keeps 2 tabs awake and the default keeps 4.

In both memory tests every tab is a different site with 900 elements, a canvas and about 6 MB of JavaScript data. Memory is what macOS counts for all of the browser's processes together, the same figure as Activity Monitor's Memory column.

Every number is in [`benchmarks/results`](benchmarks/results) or the [engine notes](docs/ENGINE.md), and you can [run the tests yourself](#benchmarks). We also tested about 30 "make Chromium faster" flags and [removed nearly all of them](docs/ENGINE.md), because they did nothing or made things worse.

## Install

**Download:** [FastChrome for Mac](https://github.com/faalbane/fastchrome/releases/latest/download/FastChrome-arm64.dmg) (Apple silicon, macOS 13 or later). Open it and drag FastChrome to Applications.

**Homebrew:**

```bash
brew install --cask faalbane/nextup/fastchrome
```

**From source**, also on Intel Macs and Linux. You need [Rust](https://rustup.rs), and on Linux an installed `chromium`.

```bash
git clone https://github.com/faalbane/fastchrome.git && ./fastchrome/install.sh
```

FastChrome looks for a new version once a day and shows an arrow on its toolbar button when there is one.

## Which tabs sleep

By default FastChrome runs in maximum memory-saving mode: the two tabs you used last stay awake until you have left them for a minute, others sleep after 20 seconds, and no more than six are awake at once. FastChrome also enforces a memory budget (one sixteenth of your Mac's RAM); above it, only the tab you are looking at stays awake. You can switch to Balanced or Relaxed anytime from the toolbar popup.

These never sleep:

- the tab on screen, pinned tabs, and sites you choose with *Keep this site awake*
- anything playing sound, in a call, showing a video stream or in picture-in-picture
- a page with text you typed, a file you added, or changes it would warn you about before closing
- a page that may use your microphone or camera, or send you notifications
- PDFs, and pages connected to a USB device

## Good to know

- **Extensions:** the Chrome Web Store's install button does not work in ungoogled-chromium, which FastChrome is built on. [This extension](https://github.com/NeverDecaf/chromium-web-store) adds it.
- **Importing** does not include saved passwords or extensions.
- **No Google account:** no sync, and no Netflix or other sites that need Widevine.
- **Privacy:** there is no telemetry. FastChrome asks GitHub once a day for the newest version number, which you can turn off. The address bar sends what you type to Google for suggestions, like Chrome. Another search engine in `chrome://settings/search` stops that.
- **If you also use plain Chromium,** macOS may ask for your password when you first open the second of the two. They share one Keychain entry, which protects your cookies.
- **Security updates** come from Chromium by way of ungoogled-chromium, so FastChrome gets them a few days after Chrome does.

## From the terminal

```bash
fastchrome --profile ultra      # keep 2 tabs awake, and use a separate profile
```

```bash
fastchrome --hot-tabs 8 --idle-sec 1800
```

```bash
fastchrome import --list        # then: fastchrome import --browser chrome --from-profile Default --cookies
```

`fastchrome --help` lists the rest. Chromium's own flags work too.

## Benchmarks

```bash
cargo build --release && python3 benchmarks/bench.py
```

This takes about half an hour and needs Google Chrome and Chromium in Applications. The browsers take turns in random order, with a warm-up that isn't counted. `live_bench.py` loads real websites, and `ablate.py` tells you whether a Chromium flag is worth having.

The comparison with other browsers is [`everyday.py`](benchmarks/everyday.py). It takes over the keyboard and mouse, so it runs on GitHub's Macs: fork this repository and start *Compare browsers* from the Actions tab.

## How it is built

| | |
|---|---|
| [`src`](src) | The launcher in Rust: prepares the profile and becomes Chromium. Also answers the extension's questions about memory and does the importing |
| [`extension`](extension) | Decides which tabs sleep. The toolbar button, the welcome page and the tracker list |
| [`packaging`](packaging) | Builds, signs and notarizes the app |
| [`docs/ENGINE.md`](docs/ENGINE.md) | What we change in Chromium, what we don't, and the measurements behind it |
| [`docs/RELEASING.md`](docs/RELEASING.md) | How to make a release |

Tests: `cargo test`, then `python3 -m unittest discover -s tests`, which drives the real browser.

Found a bug? [Open an issue](https://github.com/faalbane/fastchrome/issues/new/choose). For security problems, see [SECURITY.md](SECURITY.md).

## Support

FastChrome is free. If it is useful to you, you can [buy me a coffee](https://buymeacoffee.com/faalbane).

[MIT License](LICENSE). FastChrome is an independent project built on Chromium. It is not affiliated with or endorsed by Google.

---

## Agent Onboarding & Contributor Reference

> **Agent Quick Start:** Read this `README.md` before editing code. See `AGENTS.md` and `CLAUDE.md` for universal contributor norms.

### Overview & Live Status
- **Repository:** `faalbane/fastchrome` (Public, default branch `main`)
- **Primary Stack:** Rust, Homebrew Tap, Shell scripts
- **Live URLs / Domains:** Use only endpoints explicitly documented in this repository or its workflows (none fabricated).

### Repository Map
| Path | Role |
|---|---|
| `Cargo.lock` | Repository directory or file |
| `Cargo.toml` | Rust workspace/crate manifest |
| `Casks` | Homebrew Cask definitions |
| `LICENSE` | Repository directory or file |
| `README.md` | Primary repository overview and agent onboarding |
| `SECURITY.md` | Documentation file |
| `assets` | Repository directory or file |
| `benchmarks` | Repository directory or file |
| `docs` | Project documentation and design notes |
| `extension` | Repository directory or file |
| `install.sh` | Shell script |
| `packaging` | Release packaging and smoke-check scripts |
| `rustfmt.toml` | Repository directory or file |
| `site` | Static landing or documentation site |
| `src` | Primary application source code |
| `tests` | Automated test suite |
| `theme` | Repository directory or file |

### Local Setup & Verification
```bash
cargo check
cargo test
packaging/release.sh --dry-run
```

### Environment & Secrets (Names Only)
Never commit, print, echo, or paste real secret values.

**GitHub Actions Secret Names:**
- None currently configured in GitHub Actions secrets (`gh secret list` returned none).

**Detected Environment Variable Names:**
- None detected in top-level manifests or `.env.example`.

### CI/CD, Deployment & Rollback
- `ci.yml` (CI): triggers on push, pull_request.
- `compare.yml` (Compare browsers): triggers on push, workflow_dispatch.
- `engine-update.yml` (Engine update check): triggers on workflow_dispatch, schedule.
- `lab.yml` (Lab): triggers on push, workflow_dispatch.
- `pages.yml` (Deploy FastChrome Landing Site (GitHub Pages)): triggers on push, workflow_dispatch.
- **Rollback:** Never force-push `main`. Roll back by reverting the offending commit on `main` (`git revert --no-edit <sha> && git push origin main`).

### Persistent State Guardrails & Contributor Rules
- Never commit `.env` files, API keys, credentials, or production user data.
- Keep persistent state outside deploy/build output directories when deploying to hosts or VMs.
- Run local verification checks before pushing, and update this `README.md` whenever architecture, commands, workflows, or env/secret names change.
- Keep documentation and user-facing text free of em dashes and en dashes.
