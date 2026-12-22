<div align="center">

<img src="assets/fastchrome-logo.png" alt="" width="128" />

# FastChrome

**Chromium that puts unused tabs to sleep, so memory stays low however many you open.**

<a href="https://github.com/faalbane/fastchrome/releases/latest/download/FastChrome-arm64.dmg"><img src="assets/download.svg" alt="Download FastChrome for Mac" height="72" /></a>
&nbsp;
<a href="https://buymeacoffee.com/faalbane"><img src="assets/coffee.svg" alt="Buy me a coffee" height="72" /></a>

Free and open source · [Homebrew and other ways to install](#install)

</div>

---

<p align="center">
  <img src="benchmarks/results/memory_benchmark.svg" alt="Memory by number of open tabs. At 100 tabs Google Chrome uses 3,850 MB and FastChrome 403 MB." width="760" />
</p>

## What you get

- **Low memory at any number of tabs.** The tabs you used last stay awake. The rest sleep, and wake when you click them.
- **Sleep that doesn't lose your work.** FastChrome looks inside a tab before putting it to sleep, and leaves it alone if there is [something to lose](#which-tabs-sleep).
- **A built-in blocker** for about 200 trackers and ad networks. It never blocks a site you visit yourself.
- **Your things from Chrome.** Bring over bookmarks, history and logins from Chrome, Brave, Arc, Edge or Vivaldi with one click.
- **Nothing running next to it.** No background helper, no local server, no open ports. FastChrome's own part is a 750 KB program that prepares your profile, turns into the browser, and is gone.

## The numbers

Measured on an Apple M4 with 24 GB on macOS 26.2 with Chrome 159.0.8154.108 and Chromium 159.0.8154.112, on 21 December 2026. Every tab is a different site with 900 elements, a canvas and about 6 MB of JavaScript data. Memory is what macOS counts for all of the browser's processes together, the same figure as Activity Monitor's Memory column, read 2 minutes 20 seconds after the last tab opened.

| Open tabs | 1 | 10 | 25 | 50 | 100 |
|---|---:|---:|---:|---:|---:|
| Google Chrome | 273 MB | 618 MB | 1,142 MB | 2,048 MB | 3,850 MB |
| Chromium | 228 MB | 575 MB | 1,099 MB | 1,966 MB | 3,812 MB |
| **FastChrome** | 216 MB | 357 MB | 370 MB | 385 MB | 403 MB |
| **FastChrome** `ultra` | 211 MB | 225 MB | 234 MB | 247 MB | 266 MB |

`ultra` keeps 2 tabs awake and the default keeps 4.

**Is it faster?** Not at drawing a page. It is the same engine, and all three browsers took 77 ms for our test page. From launch to a finished page took FastChrome 0.9 s, Chrome 1.0 s and plain Chromium 0.7 s; loading our extension costs a little. A page heavy with trackers can finish much sooner, because they don't load. Other pages took about as long as in Chrome, or up to a tenth of a second longer. Clicking a sleeping tab loads its page again, so it is as quick as your connection to that site.

Real websites, median of nine loads with the middle half of the results in brackets:

| Finished loading | Google Chrome | FastChrome |
|---|---:|---:|
| The Verge | didn't finish in 25 s | 3.3 s (2.9 to 3.9) |
| Wikipedia | 0.3 s (0.3 to 9.5) | 0.4 s (0.3 to 0.6) |
| MDN | 0.2 s (0.2 to 0.3) | 0.3 s (0.2 to 0.3) |
| Hacker News | 0.5 s (0.4 to 0.6) | 0.5 s (0.5 to 0.8) |
| Memory with all four open | 1,586 MB | 943 MB |

Every number here is in [`benchmarks/results`](benchmarks/results), and you can [run them yourself](#benchmarks). We also tested about 30 "make Chromium faster" flags and [removed nearly all of them](docs/ENGINE.md), because they did nothing or made things worse.

## Install

**Download:** [FastChrome for Mac](https://github.com/faalbane/fastchrome/releases/latest/download/FastChrome-arm64.dmg) (Apple silicon, macOS 13 or later). Open it and drag FastChrome to Applications.

**Homebrew:**

```bash
brew tap faalbane/fastchrome https://github.com/faalbane/fastchrome
```

```bash
brew install --cask fastchrome
```

**From source**, also on Intel Macs and Linux. You need [Rust](https://rustup.rs), and on Linux an installed `chromium`.

```bash
git clone https://github.com/faalbane/fastchrome.git && ./fastchrome/install.sh
```

FastChrome looks for a new version once a day and shows an arrow on its toolbar button when there is one.

## Which tabs sleep

By default the four tabs you used last stay awake until you have left them for ten minutes. Others sleep after two minutes, so going back and forth between a few tabs never makes you wait, and no more than twelve are awake at once. FastChrome also has a memory budget, an eighth of your Mac's memory. Above it, only the tabs you are looking at stay awake.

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

This takes about fifteen minutes and needs Google Chrome and Chromium in Applications. The browsers take turns in random order, with a warm-up that isn't counted. `live_bench.py` loads real websites, and `ablate.py` tells you whether a Chromium flag is worth having.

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
