# Releasing FastChrome

## Every release

1. **Engine.** Check `packaging/engine.json` is the newest
   [ungoogled-chromium for macOS](https://github.com/ungoogled-software/ungoogled-chromium-macos/releases).
   The *Engine update check* workflow opens an issue when it isn't. Ship these within a few days:
   most of them fix security holes that are being used.
2. **Version.** The same number in `Cargo.toml` and `extension/manifest.json`. Run `cargo build` so
   `Cargo.lock` follows.
3. **Tests.** `cargo test && cargo build --release && python3 -m unittest discover -s tests`
4. **Build, sign, notarize.** See the top of [`packaging/release.sh`](../packaging/release.sh).
5. **Try the DMG** on a Mac or user account that has never had FastChrome:
   - It opens without a security warning, and the first launch shows the welcome page.
   - Import from Chrome with logins: macOS asks for the keychain, FastChrome restarts, and you are
     signed in to a site you were signed in to in Chrome.
   - A video call works, and macOS asks for camera and microphone in FastChrome's name.
   - YouTube plays. (Netflix and other Widevine sites do not: ungoogled-chromium has no Widevine.)
   - Set it as the default browser, quit it, and click a link in another app. Click a second one
     while it is running. Both open.
   - There is one Dock icon, and Activity Monitor shows no `FastChrome` helper next to it.
6. **Publish.** `release.sh` prints the `gh release create` command.
7. **Homebrew.** In [homebrew-nextup](https://github.com/faalbane/homebrew-nextup) run `./bump.sh fastchrome`, commit and
   push. Its CI installs the new version on a clean Mac.

## Product Hunt

Decide first:

- [ ] **Name and icon.** "Chrome" is a Google trademark, and the icon is Chrome's logo in flames.
      Google asks others not to use either in a product's name or logo, and a complaint could take
      down the repository, the Product Hunt page or the domain in launch week. Changing it now is
      an afternoon. Changing it after launch loses the links and the name people remember.
- [ ] **Whose signature.** Everyone who opens the app can see the Developer ID name. Use the
      company you want them to see.
- [ ] **Who ships security updates**, and how fast, for as long as people use this.

Before launch day:

- [ ] A signed, notarized release is up, and the README's download button gets it.
- [ ] `brew install --cask` works on a clean Mac.
- [ ] Benchmarks are fresh and every number in the README is in `benchmarks/results/`.
- [ ] GitHub: description, topics and social preview image say the same as the README.
- [ ] Issues are on, with a template that asks for the macOS version, FastChrome version and Mac model.
- [ ] A private way to report security problems: *Settings → Security → Private vulnerability reporting*.
- [ ] Gallery: the memory chart, the popup with sleeping tabs, and a 30-second recording of opening
      50 tabs next to Activity Monitor.

What people will ask, with honest answers:

- *Is it faster than Chrome?* At rendering a page, no: it is the same engine. Pages with a lot of
  trackers finish sooner, because the trackers don't load.
- *How is this different from Chrome's Memory Saver?* It is much more eager, it never unloads
  unsent text or a call, and it blocks trackers.
- *Can I install extensions?* Not from the Chrome Web Store page directly. ungoogled-chromium needs
  a [helper extension](https://github.com/NeverDecaf/chromium-web-store) for that.
- *Does it sync?* No. There is no Google account integration.
- *Does it phone home?* One request a day to GitHub to look for a newer release. It can be turned
  off. Like Chrome, it sends what you type in the address bar to Google for suggestions. Pick
  another search engine in `chrome://settings/search` to stop that.
