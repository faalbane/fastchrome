# Ready-to-Paste Audit Prompt for Claude

Copy and paste the prompt below straight into Claude Code / Claude:

---

```text
Please audit the open-source FastChrome repository at https://github.com/faalbane/fastchrome (or local path /Users/godfirstamen/.gemini/antigravity/scratch/fastchrome).

Start by reading `AUDIT_HANDOFF.md`, `README.md`, `fastchrome/profiles.py`, `fastchrome/governor.py`, `fastchrome/memory.py`, `fastchrome/importer.py`, and `extension/background.js`.

Our goal: make FastChrome the fastest AND most memory-efficient Chromium browser on earth before launching on Product Hunt (free & open source with a coffee tip jar).

We've already shipped v0.5.0 with:
- Binary-verified Chromium 159 flags (`SkiaGraphite`, `EnableDrDc`, `BoostRenderProcessForLoading`, `PreconnectToSearch`, `EnableEarlyHints`, `HttpCacheNoVarySearch`, `ThreadedBodyLoader`, `RendererSideContentDecoding`, `Canvas2DHibernation`, `PartitionAllocMemoryReclaimer`, `MemoryPurgeInBackground`, `V8FlushCodeBasedOnTabVisibility`, `CompressParkableStrings`, full Site Isolation ON)
- Adaptive Auto-Turbo O(1) tab hibernation + direct kernel RAM-pressure eviction (`phys_mb > 768 MB`) + lazy unsaved-form protection + 200-rule native C++ DNR ad/tracker blocker + Google Search omnibox override
- Apple Silicon P-Core (`QOS_CLASS_USER_INTERACTIVE`) browser launch + E-Core (`QOS_CLASS_BACKGROUND` + `nice +12`) background governor + zero-fork `proc_listchildpids` kernel memory probing (<0.2ms)
- 54 ms lock-free APFS CoW multi-browser importer + standalone single-Dock-icon `/Applications/FastChrome.app`

Please perform a ruthless adversarial engineering audit and implement any remaining real, empirically benchmarked wins:
1. Run `python3 benchmarks/bench.py` and `python3 benchmarks/live_bench.py` to establish your baseline and verify every optimization with before/after measurements (reject any placebo or regressing flags).
2. Audit `extension/background.js`, `fastchrome/governor.py`, and `fastchrome/bridge.py` for any edge cases, race conditions, security flaws, or hidden latency/memory leaks.
3. Evaluate rewriting the ~21 MB Python launcher/governor/bridge into a single tiny native Swift or Rust binary (~2 MB RAM, <10 ms launch, eliminates Python dependency & macOS "Python wants local network" prompt).
4. Audit our 6 C++ patches (`chromium-patches/`) and `build/args.*.gn` (`PGO + ThinLTO + -O3`) and prepare a clean Product Hunt release checklist (Homebrew Cask formula, `.dmg` packager script, and Apple Developer ID signing/notarization script).
```
