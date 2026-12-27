"""End-to-end tests: the real launcher, real headless Chromium, the real engine extension.

They check what FastChrome promises its users ("never lose a draft", "never drop a call") rather
than how it is written. Skipped when Chromium or the built launcher is missing.

    cargo build --release && python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import fcntl
import hashlib
import http.server
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

from benchmarks.browser import CHROMIUM, FASTCHROME, REPO_ROOT, Browser, fastchrome_command, wait_for
from benchmarks.cdp import CDPClient, CDPError, wait_for_cdp
from benchmarks.memory import measure_process_tree
from benchmarks.workload_server import QuietHTTPServer

ENGINE_URL = "chrome-extension://oedomjkkbomffeiibpkncbdoajcjijpg/"
READY = CHROMIUM is not None and FASTCHROME.is_file()
needs_browser = unittest.skipUnless(READY, "needs Chromium and target/release/fastchrome")

PAGES = {
    "/asks-before-leaving": "<script>addEventListener('beforeunload', e => e.preventDefault())</script>",
    "/asks-the-old-way": "<script>onbeforeunload = () => 'Leave?'</script>",
    "/says-goodbye": "<script>addEventListener('beforeunload', () => 1)</script>",
    "/dropzone": "<body style='height:100vh' ondragover='event.preventDefault()' "
                 "ondrop='event.preventDefault(); window.got = 1'>drop here",
    # Like Monaco, Ace and CodeMirror 5: the text ends up in a script, not in a field.
    "/code-editor": "<div class='CodeMirror'><textarea id=d></textarea></div><script>window.text = '';"
                    "d.addEventListener('input', () => { text += d.value; d.value = '' })</script>",
    "/watching": "<canvas id=c></canvas><video id=v muted autoplay></video>"
                 "<script>c.getContext('2d'); onload = () => { v.srcObject = c.captureStream() }</script>",
    "/chatty": "<iframe id=f></iframe><script>setInterval(() => { f.src = '/plain?' + Date.now() }, 400)</script>",
    "/plain": "<title>plain</title><p>plain page</p>",
    # What React does to every controlled input: mirror `value` into `defaultValue` on each keystroke.
    "/react-form": (
        "<title>react</title><textarea id=d></textarea>"
        "<script>d.addEventListener('input',()=>{d.defaultValue=d.value})</script>"
    ),
    "/plain-form": "<title>form</title><textarea id=d></textarea>",
    "/shadow-form": (
        "<title>shadow</title><x-c></x-c><script>customElements.define('x-c',class extends HTMLElement{"
        "constructor(){super();this.attachShadow({mode:'open'}).innerHTML='<textarea id=d></textarea>';}});"
        "window.d=document.querySelector('x-c').shadowRoot.getElementById('d')</script>"
    ),
    "/iframe-form": "<title>iframe</title><iframe id=f src='/plain-form'></iframe>",
    "/checkbox-form": "<title>checkbox</title><input type=checkbox id=d>",
    "/call": (
        "<title>call</title><script>navigator.mediaDevices.getUserMedia({audio:true})"
        ".then(s=>{window.s=s;window.live=true})</script>"
    ),
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        body = PAGES.get(self.path.split("?")[0], "<title>x</title>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Product(Browser):
    """FastChrome on a fresh profile, plus a local website to visit."""

    # By default nothing sleeps on its own, so only a test's own sweeps discard anything.
    def __init__(self, idle_sec: int = 3600, hot_tabs: int = 4, extra: list[str] | None = None,
                 env: dict[str, str] | None = None, profile: str | None = None) -> None:
        self.srv = QuietHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://localhost:{self.srv.server_address[1]}"
        self.sessions: dict[str, str] = {}
        limits = ["--idle-sec", str(idle_sec), "--hot-tabs", str(hot_tabs), "--ram-limit", "1000000"]
        super().__init__(
            fastchrome_command(*limits, "--use-fake-device-for-media-stream", "--use-mock-keychain", *(extra or [])),
            env=env, profile=profile,
        )
        self.engine("1")

    def close(self) -> None:
        super().close()
        self.srv.shutdown()
        self.srv.server_close()

    def engine(self, expr: str) -> Any:
        """Runs code in the engine's service worker, waking it if Chromium has stopped it."""

        def worker() -> str | None:
            for t in self.targets("service_worker"):
                if t["url"].startswith(ENGINE_URL + "background"):
                    with_session = self.attach(t["targetId"])
                    try:
                        if self.js(with_session, "typeof sweepTabs") == "function":
                            return with_session
                    except CDPError:
                        pass
            return None

        return self.js(wait_for(worker, "the engine to start", 20), expr)

    def session(self, tid: str) -> str:
        if tid not in self.sessions:
            self.sessions[tid] = self.attach(tid)
        return self.sessions[tid]

    def open(self, path: str) -> str:
        tid = self.new_tab(self.base + path)
        # A new target starts on a blank document that already reports "complete", so check the URL too.
        self.until(self.session(tid), f"document.readyState === 'complete' && location.href === {json.dumps(self.base + path)}")
        return tid

    def type_into(self, tid: str, text: str, field: str = "d") -> None:
        s = self.session(tid)
        self.js(s, f"{field}.focus()")
        self.cdp.call("Input.insertText", {"text": text}, s)
        got = self.js(s, f"{field}.value")
        assert got == text, f"test setup: typed {text!r} but the field holds {got!r}"

    def tabs(self) -> list[dict[str, Any]]:
        return self.engine("chrome.tabs.query({})")  # type: ignore[no-any-return]

    def asleep(self) -> list[str]:
        """Paths of the sleeping tabs."""
        return sorted(t["url"].removeprefix(self.base) for t in self.tabs() if t["discarded"])

    def awake(self) -> str:
        """What the engine knows about the tabs that are awake, for failure messages."""
        return json.dumps(self.engine("""(async () => {
          const r = await loadRecency(), now = Date.now(), ago = (t) => Math.round((now - (t || 0)) / 1000);
          return (await chrome.tabs.query({})).filter((t) => !t.discarded).map((t) => ({ url: t.url, active: t.active,
            status: t.status, audible: t.audible, seen: ago(r.lastSeen[t.id]), accessed: ago(t.lastAccessed),
            keep: ago(r.keepUntil[t.id]) }));
        })()"""), indent=1)

    def sweep_later(self, seconds: int) -> None:
        """Runs a sweep that believes this much time has passed."""
        self.engine(f"sweepTabs(false, Date.now() + {seconds} * 1000)")

    def sweep_an_hour_later(self) -> None:
        self.sweep_later(3700)

    def restart_engine(self) -> None:
        """Stops the service worker the way Chromium does after 30 s idle."""
        old = next(t["targetId"] for t in self.targets("service_worker") if t["url"].startswith(ENGINE_URL))
        self.cdp.call("Target.closeTarget", {"targetId": old})
        wait_for(lambda: old not in [t["targetId"] for t in self.targets("service_worker")], "the engine to stop")


@needs_browser
class TestNothingIsLost(unittest.TestCase):
    """Tabs the README promises are never put to sleep."""

    def setUp(self) -> None:
        self.b = Product()
        self.addCleanup(self.b.close)

    def assert_stays_awake(self, path: str) -> None:
        self.b.open("/plain")
        self.b.sweep_an_hour_later()
        self.assertNotIn(path, self.b.asleep())

    def test_idle_tab_sleeps(self) -> None:
        # Without this the other tests here would pass on an engine that does nothing.
        self.b.open("/plain")
        self.b.open("/plain?front")
        self.b.sweep_an_hour_later()
        self.assertEqual(self.b.asleep(), ["/plain"])

    def test_draft(self) -> None:
        self.b.type_into(self.b.open("/plain-form"), "my draft")
        self.assert_stays_awake("/plain-form")

    def test_draft_in_react_field(self) -> None:
        self.b.type_into(self.b.open("/react-form"), "my draft")
        self.assert_stays_awake("/react-form")

    def test_draft_in_iframe(self) -> None:
        self.b.type_into(self.b.open("/iframe-form"), "my draft", field="f.contentWindow.d")
        self.assert_stays_awake("/iframe-form")

    def test_draft_in_shadow_dom(self) -> None:
        self.b.type_into(self.b.open("/shadow-form"), "my draft")
        self.assert_stays_awake("/shadow-form")

    def test_changed_checkbox(self) -> None:
        self.b.js(self.b.session(self.b.open("/checkbox-form")), "d.click()")
        self.assert_stays_awake("/checkbox-form")

    def test_page_that_asks_before_leaving(self) -> None:
        self.b.open("/asks-before-leaving")
        self.b.open("/asks-the-old-way")
        self.b.open("/says-goodbye")  # has a handler too, but does not object
        self.b.open("/plain")
        self.b.sweep_an_hour_later()
        self.assertEqual(self.b.asleep(), ["/says-goodbye"])

    def test_text_in_a_code_editor(self) -> None:
        s = self.b.session(self.b.open("/code-editor"))
        self.b.js(s, "d.focus()")
        self.b.cdp.call("Input.insertText", {"text": "x = 1"}, s)
        self.assertEqual(self.b.js(s, "text + '|' + d.value"), "x = 1|")
        self.assert_stays_awake("/code-editor")

    def test_unused_code_editor_sleeps(self) -> None:
        self.b.open("/code-editor")
        self.b.open("/plain")
        self.b.sweep_an_hour_later()
        self.assertEqual(self.b.asleep(), ["/code-editor"])

    def test_dropped_file(self) -> None:
        s = self.b.session(self.b.open("/dropzone"))
        data = {"items": [], "files": [str(REPO_ROOT / "LICENSE")], "dragOperationsMask": 1}
        for kind in ("dragEnter", "dragOver", "drop"):
            self.b.cdp.call("Input.dispatchDragEvent", {"type": kind, "x": 50, "y": 50, "data": data}, s)
        self.b.until(s, "window.got === 1")
        self.assert_stays_awake("/dropzone")

    def test_silent_video_stream(self) -> None:
        self.b.until(self.b.session(self.b.open("/watching")), "v.srcObject?.active")
        self.assert_stays_awake("/watching")

    def test_draft_among_many_idle_tabs(self) -> None:
        self.b.type_into(self.b.open("/plain-form"), "my draft")
        for i in range(14):
            self.b.open(f"/plain?{i}")
        for _ in range(3):  # like the product, give tabs that did not answer in time another turn
            self.b.sweep_an_hour_later()
        asleep = self.b.asleep()
        self.assertNotIn("/plain-form", asleep)
        self.assertGreaterEqual(len(asleep), 12, self.b.awake())

    def test_draft_when_sleeping_everything_now(self) -> None:
        self.b.type_into(self.b.open("/plain-form"), "my draft")
        self.b.open("/plain")
        self.b.engine("sweepTabs(true)")
        self.assertNotIn("/plain-form", self.b.asleep())

    def test_silent_call(self) -> None:
        self.b.cdp.call("Browser.grantPermissions", {"origin": self.b.base, "permissions": ["audioCapture"]})
        self.b.until(self.b.session(self.b.open("/call")), "window.live === true")
        self.assert_stays_awake("/call")


@needs_browser
class TestWhichTabsSleep(unittest.TestCase):
    def test_recent_tabs_stay_awake(self) -> None:
        b = Product(hot_tabs=4)
        self.addCleanup(b.close)
        for i in range(8):
            b.open(f"/plain?{i}")
        b.sweep_later(150)
        # Four awake including the one on screen. about:blank is not a web page, so it doesn't count.
        self.assertEqual(b.asleep(), [f"/plain?{i}" for i in range(4)])

    def test_going_back_and_forth_between_tabs_never_wakes_one(self) -> None:
        b = Product(hot_tabs=4)
        self.addCleanup(b.close)
        for i in range(12):
            b.open(f"/plain?{i}")
        b.sweep_later(10)
        self.assertEqual(b.asleep(), [])
        # But a pile of new tabs does not stay awake: three times the limit is enough.
        for i in range(12, 16):
            b.open(f"/plain?{i}")
        b.sweep_later(10)
        self.assertEqual(b.asleep(), [f"/plain?{i}" for i in range(4)])

    def test_tabs_that_never_sleep_do_not_use_up_the_limit(self) -> None:
        b = Product(hot_tabs=4)
        self.addCleanup(b.close)
        for i in range(4):
            b.open(f"/plain?pinned{i}")
        b.engine("chrome.tabs.query({}).then(ts => Promise.all(ts.filter(t => t.url.includes('pinned')).map(t => chrome.tabs.update(t.id, {pinned: true}))))")
        for i in range(10):
            b.open(f"/plain?{i}")
        b.sweep_later(150)
        self.assertEqual(b.asleep(), [f"/plain?{i}" for i in range(6)])
        # The four left awake are within the limit, so another sweep changes nothing.
        b.sweep_later(150)
        self.assertEqual(len(b.asleep()), 6)

    def test_order_survives_an_engine_restart(self) -> None:
        b = Product(hot_tabs=3)
        self.addCleanup(b.close)
        oldest = b.open("/plain?oldest")
        b.open("/plain?middle")
        b.cdp.call("Target.activateTarget", {"targetId": oldest})  # opened first, but now the most recent
        time.sleep(2.4)  # let the engine save its state
        b.restart_engine()
        b.open("/plain?a")
        b.open("/plain?b")
        b.sweep_later(150)
        self.assertIn("/plain?middle", b.asleep())
        self.assertNotIn("/plain?oldest", b.asleep())

    def test_a_page_that_keeps_refreshing_a_frame_changes_nothing(self) -> None:
        """Such a page must neither hold up the other tabs' sleep nor stay awake itself."""
        b = Product(hot_tabs=1, idle_sec=5)
        self.addCleanup(b.close)
        for path in ("/chatty?behind", "/plain", "/chatty?front"):
            b.open(path)
        wait_for(lambda: b.asleep() == ["/chatty?behind", "/plain"], "both tabs to sleep", 25, gap=1)

    def test_leaving_a_tab_starts_its_clock(self) -> None:
        """Reading a page for longer than the idle limit must not make it sleep the moment you leave."""
        b = Product(idle_sec=5)
        self.addCleanup(b.close)
        b.open("/plain?reading")
        time.sleep(6.5)
        b.open("/plain?next")
        time.sleep(2.5)  # the engine sweeps about a second after a switch
        self.assertEqual(b.asleep(), [])


@needs_browser
class TestSpeed(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Product()
        self.addCleanup(self.b.close)

    def test_the_engine_sets_no_alarm_when_nothing_can_sleep(self) -> None:
        def alarm() -> Any:
            return self.b.engine("chrome.alarms.get('fastchrome-sweep')")

        self.b.engine("sweepTabs()")
        self.assertIsNone(alarm())
        self.b.open("/plain")
        self.b.open("/plain?front")
        self.b.engine("sweepTabs()")
        due = alarm()["scheduledTime"] / 1000 - time.time()
        self.assertTrue(25 < due <= 180, due)
        self.b.sweep_an_hour_later()
        self.assertEqual(self.b.asleep(), ["/plain"])
        self.assertIsNone(alarm())

    def test_going_back_three_pages_loads_none_of_them_again(self) -> None:
        s = self.b.session(self.b.open("/plain?0"))
        for i in range(1, 4):
            self.b.js(s, f"window.mark = {i - 1}; location.href = '/plain?{i}'")
            self.b.until(s, f"location.search === '?{i}' && document.readyState === 'complete'")
            time.sleep(0.3)
        for i in (2, 1, 0):
            self.b.js(s, "history.back()")
            self.b.until(s, f"location.search === '?{i}' && document.readyState === 'complete'")
            self.assertEqual(self.b.js(s, "window.mark"), i, "the page was loaded again")

    def test_no_hidden_pages(self) -> None:
        time.sleep(1)
        infos = self.b.cdp.call("Target.getTargets")["targetInfos"]
        urls = {t["url"] for t in infos if not t["url"].startswith(ENGINE_URL)}
        self.assertLessEqual(urls, {"about:blank", "chrome://newtab/", "chrome://new-tab-page-third-party/"})


@needs_browser
class TestLauncher(unittest.TestCase):
    def test_becomes_the_browser_and_leaves_nothing_behind(self) -> None:
        b = Product()
        self.addCleanup(b.close)
        ps = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True, check=True).stdout
        mine = {int(line.split()[0]): line for line in ps.splitlines() if b.dir in line}
        self.assertIn(CHROMIUM, mine[b.proc.pid], "the launcher did not turn into Chromium")
        self.assertEqual([line for line in mine.values() if str(FASTCHROME) in line], [], "a helper is still running")

    @unittest.skipUnless(platform.system() == "Darwin", "uses lsof")
    def test_listens_on_no_port(self) -> None:
        """No debugging port, no local web server: nothing for other programs to connect to."""
        with tempfile.TemporaryDirectory(prefix="fastchrome-run-", ignore_cleanup_errors=True) as tmp:
            proc = subprocess.Popen(fastchrome_command("--profile-dir", tmp, "--headless=new", "--use-mock-keychain", "about:blank"))
            try:
                wait_for(lambda: Path(tmp, "SingletonLock").is_symlink(), "the browser to start", 20)
                time.sleep(3)
                pids = ",".join(str(p.pid) for p in measure_process_tree(proc.pid, tmp).processes)
                out = subprocess.run(["lsof", "-nP", "-a", "-iTCP", "-sTCP:LISTEN", "-p", pids], capture_output=True, text=True)
                self.assertEqual(out.stdout, "")
            finally:
                proc.terminate()
                proc.wait(15)

    def test_second_launch_leaves_the_open_profile_alone(self) -> None:
        # Headless Chromium refuses to pass URLs to a running instance, so this cannot check that the
        # tab opens (docs/RELEASING.md has that as a manual step), only that no file is rewritten.
        b = Product(idle_sec=1234)
        self.addCleanup(b.close)
        config = Path(b.dir, "FastChromeEngine/config.json")
        before = config.read_text()
        subprocess.run(
            fastchrome_command("--profile-dir", b.dir, "--idle-sec", "9", "--headless=new", "--use-mock-keychain"),
            timeout=20, check=False,
        )
        self.assertEqual(config.read_text(), before)
        self.assertEqual(b.js(b.first_page(), "1 + 1"), 2)

    def test_browser_holds_the_profile_until_it_has_quit(self) -> None:
        """`fastchrome import` must never swap files under a browser that is starting, running or quitting."""
        with tempfile.TemporaryDirectory(prefix="fastchrome-run-", ignore_cleanup_errors=True) as tmp:

            def in_use() -> bool:
                with open(Path(tmp, ".in-use"), "w") as f:
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        return False
                    except BlockingIOError:
                        return True

            proc = subprocess.Popen(fastchrome_command("--profile-dir", tmp, "--headless=new", "--use-mock-keychain", "about:blank"))
            wait_for(lambda: Path(tmp, "SingletonLock").is_symlink(), "the browser to start", 20)
            self.assertTrue(in_use())
            refused = subprocess.run([str(FASTCHROME), "import", "--profile-dir", tmp], capture_output=True, text=True)
            self.assertIn("quit FastChrome first", refused.stderr)
            proc.terminate()
            proc.wait(15)
            wait_for(lambda: not in_use(), "the lock to be released with the browser", 5)

    def test_reads_memory_through_the_native_host(self) -> None:
        b = Product()
        self.addCleanup(b.close)
        for i in range(3):
            b.open(f"/plain?{i}")
        time.sleep(1.5)
        ours = b.engine("queryLiveRamMb()")
        self.assertIsNotNone(ours, "the extension could not reach the native host")
        # benchmarks/memory.py walks the process list on its own, so this is a second opinion.
        self.assertAlmostEqual(ours, b.memory_mb(), delta=0.15 * ours)

    def test_import_from_the_welcome_page(self) -> None:
        """Click Import: data is copied, the browser restarts, the data and the open tabs are there."""
        home = Path(tempfile.mkdtemp(prefix="fastchrome-home-"))
        chrome = home / ("Library/Application Support/Google/Chrome" if platform.system() == "Darwin" else ".config/google-chrome")
        (chrome / "Default").mkdir(parents=True)
        # A profile name with markup in it must show up as text.
        name = "<img src=x onerror=window.hacked=1>"
        (chrome / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Default": {"name": name}}}}))
        bookmark = {"type": "url", "name": "From Chrome", "url": "https://example.com/", "id": "9", "guid": "0bc5d13f-2cba-5d74-951f-3f233fe6c908"}
        folder = lambda i, n, kids: {"type": "folder", "id": i, "name": n, "children": kids}  # noqa: E731
        (chrome / "Default/Bookmarks").write_text(json.dumps({"version": 1, "roots": {
            "bookmark_bar": folder("1", "Bar", [bookmark]), "other": folder("2", "Other", []), "synced": folder("3", "Mobile", [])}}))

        b = Product(env={**os.environ, "HOME": str(home)})
        self.addCleanup(b.close)
        b.open("/plain?keep-me")
        page = b.attach(b.new_tab(ENGINE_URL + "welcome.html"))
        b.until(page, "document.querySelectorAll('.profile button').length === 1")
        self.assertIn(name, b.js(page, "document.getElementById('profiles').textContent"))
        self.assertIsNone(b.js(page, "window.hacked"))

        old_pid = b.proc.pid
        b.js(page, "document.getElementById('cookies').checked = false; document.querySelector('.profile button').click()")
        b.proc.wait(20)  # collects the old process, as launchd would

        new_pid = 0

        def restarted() -> bool:
            nonlocal new_pid
            lock = Path(b.dir, "SingletonLock")
            new_pid = int(os.readlink(lock).rsplit("-", 1)[1]) if lock.is_symlink() else 0
            return new_pid not in (0, old_pid)

        wait_for(restarted, "the browser to start again", 20)
        self.addCleanup(lambda: os.kill(new_pid, 15))
        b.cdp = CDPClient(wait_for_cdp(b.port, timeout=20)["webSocketDebuggerUrl"], timeout=20)
        titles = b.engine("new Promise(r => chrome.runtime.sendNativeMessage(NATIVE_HOST, {cmd:'profiles'}, r)).then(r => r.profiles.length)")
        self.assertEqual(titles, 1)
        saved = json.loads(Path(b.dir, "Default/Bookmarks").read_text())
        self.assertEqual(saved["roots"]["bookmark_bar"]["children"][0]["name"], "From Chrome")
        restored = lambda: [t["url"] or t.get("pendingUrl") for t in b.tabs()]  # noqa: E731
        wait_for(lambda: b.base + "/plain?keep-me" in restored(), f"the old tabs to come back, got {restored()}")


@needs_browser
class TestPro(unittest.TestCase):
    # A key for this test only, and the public half of the throwaway key that signed it.
    PUBLIC = "boowiprE0eXhVxbJ1scmzdpd9O3+TE7ZPJxsqq3rQ8Q="
    SIGNED = ("US8TXN7UL59G62ZEYHLQ3F52DWL5F9VLKARNLEHMWP4U3SRDAR5WAHMT29ALVR8SHPEPZD"
              "87WV326GMZDUFVW7B6W9VB6MNALUUU4AWV3ZAN7VZTWCUY4CS")

    @staticmethod
    def key(prefix: str, salt: str, *parts: str) -> str:
        """Made here, not written down, so this public file hands out no key that works."""
        digest = hashlib.sha256(":".join((salt, *parts)).encode()).digest()
        return "-".join((prefix, *parts, "".join("ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[b % 32] for b in digest[:4])))

    def test_which_keys_turn_pro_on(self) -> None:
        b = Product()
        self.addCleanup(b.close)
        page = b.attach(b.new_tab(ENGINE_URL + "pro.html"))
        badge = "document.getElementById('proBadge').textContent"
        # The badge says so before pro.js has run, so wait for the script as well.
        b.until(page, f"document.readyState === 'complete' && {badge} === 'Free Preview'")

        def activate(key: str) -> None:
            b.js(page, f"document.getElementById('toast').textContent = ''; document.getElementById('licenseInput').value = "
                       f"{json.dumps(key)}; document.getElementById('activateBtn').click()")
            b.until(page, "document.getElementById('toast').textContent !== ''")

        nextup = "NextUp-Mac-v1-2026"
        activate(self.key("NEXTUP", nextup, "LENS", "ABCD", "2345"))
        self.assertEqual(b.js(page, badge), "Free Preview", "a key for another single app must not work here")

        # Anyone could make the first keys. They no longer turn Pro on, but whoever has one in use keeps Pro.
        for first in (self.key("NEXTUP", nextup, "ALL", "ABCD", "2345"), self.key("NEXTUP", nextup, "TEAM", "ABCD", "2345"),
                      self.key("FCPRO", "FastChrome-Pro-v1-2026-Tavern", "ABCD", "2345")):
            activate(first)
            self.assertIn("Already paid?", b.js(page, "document.getElementById('toast').textContent"))
            self.assertEqual(b.js(page, badge), "Free Preview")
            b.js(page, f"chrome.storage.local.set({{proLicense: {json.dumps(first)}}}).then(refreshAll)")
            b.until(page, f"{badge} === 'Pro Active'")
            b.js(page, "chrome.storage.local.remove('proLicense').then(refreshAll)")
            b.until(page, f"{badge} === 'Free Preview'")

        # A signed key, checked with the other half of a throwaway key. Pasted the way Notes does it:
        # lower case, with dashes for hyphens.
        signed = f"NEXTUP-FAST-{self.SIGNED}".lower().replace("-", "\u2013")
        activate(signed)
        self.assertEqual(b.js(page, badge), "Free Preview", "not signed by our server")
        b.js(page, f"(() => {{ const real = isSigned; isSigned = (plan, body) => real(plan, body, {json.dumps(self.PUBLIC)}); }})()")
        activate(signed)
        b.until(page, f"{badge} === 'Pro Active'")

    def test_the_engine_checks_signatures(self) -> None:
        """A key signed with a throwaway key, checked with its public half: it does not open FastChrome."""
        b = Product()
        self.addCleanup(b.close)
        page = b.attach(b.new_tab(ENGINE_URL + "pro.html"))
        b.until(page, "document.readyState === 'complete' && typeof isSigned === 'function'")
        body, public = self.SIGNED, self.PUBLIC
        for text, wanted in ((body, True), ("B" + body[1:] if body[0] != "B" else "C" + body[1:], False)):
            self.assertEqual(b.js(page, f"isSigned('FAST', {json.dumps(text)}, {json.dumps(public)})"), wanted)
        self.assertFalse(b.js(page, f"isSigned('ALL', {json.dumps(body)}, {json.dumps(public)})"), "sold as something else")


@needs_browser
class TestUpdateNotice(unittest.TestCase):
    def test_an_update_replaces_the_running_engine(self) -> None:
        """Chromium prefers the background script it already knows, even if the file has changed."""
        old = (REPO_ROOT / "extension/background.js").read_text() + "\nself.OLD = true;\n"
        manifest = json.loads((REPO_ROOT / "extension/manifest.json").read_text())
        for version, worker in (("0.6.0", "background.js"), ("0.6.0.1", "background-0123456789abcdef.js")):
            with self.subTest(worker), tempfile.TemporaryDirectory(prefix="fastchrome-run-", ignore_cleanup_errors=True) as tmp:
                engine = Path(tmp) / "FastChromeEngine"
                shutil.copytree(REPO_ROOT / "extension", engine)
                (engine / "background.js").rename(engine / worker)
                (engine / worker).write_text(old)
                (engine / "manifest.json").write_text(json.dumps(
                    {**manifest, "version": version, "background": {"service_worker": worker}}))
                with Browser([CHROMIUM, f"--load-extension={engine}", "--use-mock-keychain"], profile=tmp) as before:
                    wait_for(lambda: before.targets("service_worker"), "the old engine", 20)
                    time.sleep(3)  # Chromium writes down which script it has
                b = Product(profile=tmp)
                try:
                    self.assertEqual(b.engine("typeof OLD"), "undefined")
                    self.assertEqual([p.name for p in engine.glob("background*")], [b.engine("location.pathname").strip("/")])
                finally:
                    b.close()

    def test_shows_newer_releases_only(self) -> None:
        b = Product()
        self.addCleanup(b.close)
        current = b.engine("ownVersion()")
        self.assertEqual(current, re.findall(r'^version = "(.+)"', (REPO_ROOT / "Cargo.toml").read_text(), re.M)[0])
        for latest, expected in [("0.10.0", "0.10.0"), ("99.0", "99.0"), (current, None), ("0.5.9", None)]:
            shown = b.engine(f"chrome.storage.local.set({{latestVersion: {json.dumps(latest)}}}).then(availableUpdate)")
            self.assertEqual(shown, expected, latest)
        b.engine("chrome.storage.local.set({latestVersion: '99.0'})")
        popup = b.attach(b.new_tab(ENGINE_URL + "popup.html"))
        b.until(popup, "document.getElementById('updateBtn').textContent === 'Update to FastChrome 99.0'")
        self.assertFalse(b.js(popup, "document.getElementById('updateBtn').hidden"))
        b.until(popup, "/^[\\d.]+[MG]$/.test(document.getElementById('ramVal').textContent)")


class TestBlocklist(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = json.loads((REPO_ROOT / "extension/turbo_rules.json").read_text())

    def test_ids_are_unique(self) -> None:
        self.assertEqual(len({r["id"] for r in self.rules}), len(self.rules))

    def test_only_blocks_third_parties(self) -> None:
        """Without this, visiting amplitude.com or mixpanel.com itself gets a broken page."""
        for rule in self.rules:
            self.assertEqual(rule["condition"].get("domainType"), "thirdParty", rule)


if __name__ == "__main__":
    unittest.main()
