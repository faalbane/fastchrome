# The engine: what FastChrome changes in Chromium, and what it doesn't

FastChrome runs [ungoogled-chromium](https://github.com/ungoogled-software/ungoogled-chromium-macos)
as its maintainers build it. The version and checksum are pinned in
[`packaging/engine.json`](../packaging/engine.json). FastChrome changes how it is started, adds one
extension, and puts it in its own app bundle.

Versions up to 0.5 also shipped about 30 "speed" flags and six C++ patches. We measured the flags,
read the patches against Chromium's source, and removed nearly all of them. This page records why,
so nobody has to do it again.

## Flags

Measured with [`benchmarks/ablate.py`](../benchmarks/ablate.py) on an Apple M4 with 24 GB, Chromium
159.0.8154.112: every arm runs once per round in random order, and a difference only counts when the
95% bootstrap interval of the median excludes zero. Startup and page speed used 14 rounds; memory,
new tabs and Back used 4 rounds, with five tabs open.

| Change | Result | Decision |
|---|---|---|
| Back/forward cache of 3 pages per tab (Chromium: 6) | Three times Back takes 12 ms each. With 1 page, as in 0.6, the second and third took 85 ms. The two extra pages cost 13 MB for articles and 88 MB for heavy web apps, and only in tabs that are awake | **Kept** |
| No spare renderer process | Saves 14 MB. New tabs 24 ms slower, Back 40 ms slower | Removed |
| `--renderer-process-limit=4` | Same cost as no spare renderer: it stops Chromium from keeping one | Removed |
| `EnableDrDc` | No faster at anything | Removed |
| `ThreadedBodyLoader`, `RendererSideContentDecoding`, `ParallelDownloading` | No measurable difference | Removed |
| `V8MemoryReducer`, `CompressParkableStrings`, `MemoryPurgeInBackground` and three more | No measurable difference | Removed |
| The whole `--enable-features` list from 0.5 | Used 24 MB more, no faster | Removed |

No flag made startup, DOM, JavaScript or canvas measurably faster than Chromium's defaults.

What we add did cost something at launch in 0.6: about 55 ms on a profile that has been used before
(40 rounds, 95% interval 8 to 116 ms). That is Chromium starting our extension; without it there was no
measurable difference.

## Memory with one page open

An almost empty browser is mostly overhead, so this is where a browser's own memory shows. Measured
45 seconds after opening one simple page on the same M4: FastChrome 0.6 took 178 MB, Chrome 159 MB and
plain Chromium 138 to 140 MB. FastChrome now takes 125 MB. What went:

| Removed | Saved |
|---|---:|
| Wide theme pictures. Chromium keeps several decoded copies of the window frame, so a 1920 px wide one costs 18 MB. Narrow tiles look the same | 22 MB |
| A hidden web page that draws the address bar's suggestions (`WebUIOmniboxPopup`). The built-in list does the same job | 16 MB |
| Our extension waking every 30 seconds. Chromium keeps an extension's process for 30 seconds after each event, so it never went away. It now sets one alarm for when the next tab is due, and none if no tab can sleep | 15 MB |
| The "Gemini in Chrome" helper extension, which cannot work in this engine because its addresses are blanked out | 14 MB, for the first 30 seconds |

The spare renderer process (12 MB) stays, because it makes new tabs faster.

## Loading before you ask

**Kept: Chromium's own prerendering** (`Prerender2`), which 0.6 had turned off. When you type the
address of a site you visit often, Chromium loads it while you are still typing. On the comparison
machines that took such a page from 292 ms to 51 ms after Return. Chrome does the same.

**Tried and dropped: fetching links when the mouse button goes down**, 90 ms before it comes up. It
halved the time a click takes, from 217 ms to 110 ms. But a page's script often steps in on the click
itself, to ask "Delete this?" for example, and by then the link has already been fetched. In our tests
that moved a WordPress post to the trash after the user had let go somewhere else, and counted a "like"
twice. No list of addresses to skip is complete, so it is not worth the 100 ms.

## What the blocker costs, and what it saves

Chromium lets an extension block requests only through its main process. As soon as one holds that
permission, every request of every page takes that detour, even with the blocker switched off. A page
of 42 files with nothing to block took 270 to 280 ms in Chrome, plain Chromium and FastChrome without
its extension, and 300 ms in FastChrome (M4, 10 to 12 rounds). Chromium's own switches for this
(`OptimizeWebRequestProxy` and three related ones) made no difference.

Real sites have plenty to block. Seven home pages, ten loads each, with and without our extension:

| Finished loading | With | Without | 95% interval of the difference |
|---|---:|---:|---|
| BBC | 0.4 s | 2.0 s | 0.1 to 2.0 s sooner |
| The Verge | 1.0 s | 2.5 s | 1.0 to 2.2 s sooner |
| The Guardian | 0.7 s | 1.1 s | 0.0 to 0.6 s sooner |
| NBC News | 3.0 s | 4.0 s | Not clear |
| ESPN | 0.5 s | 0.7 s | Not clear |
| GitHub | 0.5 s | 0.5 s | Not clear |
| CNN | 2.6 s | 2.5 s | Not clear |

The first content appeared equally soon either way, as far as this test can tell. So the blocker
stays on. A filter that runs inside the page would avoid the detour; that is the next thing to try.

## Switches Chrome turns on from a distance

Google switches features on in Chrome remotely, and ungoogled-chromium removes that. So we tried the
ones that promise speed or memory, grouped, with [`benchmarks/lab.py`](../benchmarks/lab.py) on
GitHub's Macs: ten rounds, against FastChrome as it was and a control arm with no change at all.
[`benchmarks/arms.json`](../benchmarks/arms.json) has the exact lists.

| Group | Result | Decision |
|---|---|---|
| Startup: early disk cache and cookies, deferred history and spelling, asynchronous start | Launch no faster than the control | Not used |
| Loading: early HTML, warm processes, new disk cache | No gain that held up. The new disk cache looked 40 ms faster alone, and did nothing together with the others | Not used |
| Two spare renderers | No faster, 9 to 14 MB more | Not used |
| V8's new memory reducer | 16 MB less four seconds after loading five tabs, but no less after 45 seconds | Not used |
| PartitionAlloc and graphics memory switches | No difference | Not used |
| No spare renderer, low-end device mode | 10 to 18 MB less, and slower tabs | Not used |
| New V8 compilers (`turbolev`, `sparkplug_plus`) | Speedometer 3.1: 21.8 and 22.1, against 21.9 and 22.9 without | Not used |

Moving the network, graphics or audio service into the browser process would save memory too. We
don't: one crash or break-in there would then reach everything.

## Flags that needed no measurement

* **Already on by default on macOS:** `SkiaGraphite`, `BoostRenderProcessForLoading`,
  `PreconnectToSearch`, `HttpCacheNoVarySearch`, `AsyncDns`, `WebAssemblyTiering`,
  `PartitionAllocMemoryReclaimer`, `UrgentPageDiscarding`, `IntensiveWakeUpThrottling`.
* **Not in this version of Chromium at all:** `EnableEarlyHints`, `ZstdContentEncoding`,
  `SpeculationRulesPrefetch`, `GlobalMediaControls`, `--aggressive-cache-discard`,
  `--media-cache-size`, `--remote-debugging-address`, `--disable-domain-reliability`,
  `--disable-client-side-phishing-detection`.
* **Harmful:** `Canvas2DHibernation` is off upstream because it blanks PDF previews and corrupts
  canvases on Apple silicon. `--disable-hang-monitor` removes the dialog for stuck pages.
  `--remote-debugging-port` lets any program on the computer read every cookie.
  `--disk-cache-size` at 128 MB only makes pages download again.

## The memory governor

Up to 0.5 a Python process asked every background page to purge its JavaScript memory over the
debugging port. `Memory.forciblyPurgeJavaScriptMemory` does not collect garbage: it destroys the
JavaScript of every page in that process, which can include the tab in front. With eight tabs open
on one site, all eight were dead within eight seconds. It saved 9 to 12 MB at 30 tabs and used 38 MB
itself. It is gone, and so is the port.

## C++ patches

None of the six applied to the tag they were written for (`git apply --check`, 159.0.8154.112).

| Patch | In the real source | Verdict |
|---|---|---|
| 0001 Disable the spare renderer | `kSpareRendererForSitePerProcess` in `content_features.cc` | Slower, see above |
| 0002 Disable the back/forward cache | `kBackForwardCache` in the same file | A smaller cache is better, and needs only a flag |
| 0003 Memory Saver after 5 minutes | The file is `components/performance_manager/user_tuning/prefs.cc` | The extension does this with more protection for unsaved work |
| 0004 Reclaim PartitionAlloc every second | There is no `kDefaultReclaimInterval` | Changes nothing that exists |
| 0005 Throttle timers after 5 s, not 5 min | It is already 60 s for a loaded page | Breaks background work in tabs that are kept awake on purpose |
| 0006 Compile everything with `-O3` | Hot code already is. Chromium's own note in `build/config/compiler/BUILD.gn` measures no real gain for the rest, and a larger binary | No gain |

## Why not build our own Chromium?

ungoogled-chromium's macOS builds already use the official-build settings, ThinLTO and Chromium's
PGO profiles, which is where compiler speed comes from. Our `args.gn` turned on the same three, and
turned **off** H.264, AAC and Widevine, so many video sites would have stopped working. The build
workflow hid failed patches, never fetched the PGO profiles, and could not finish within GitHub's
six-hour limit.

A fork also has to rebuild and re-test for each Chromium security release, usually within days.
That is worth it for a change that can't be made any other way. We have none yet.
