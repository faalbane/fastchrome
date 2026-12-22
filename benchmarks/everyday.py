#!/usr/bin/env python3
"""What a person waits for, measured the same way in every Mac browser: launch, new tab, clicking a
link, going to a favourite site, page load, switching tabs, Speedometer 3.1 and memory.

No browser is asked anything. Real windows are driven with `open` and real keystrokes, and the pages
themselves report to a local server when they are on screen. So Safari, Firefox and the Chromium
family are all measured by exactly the same yardstick, with their default settings.

It takes over the keyboard and uses each browser's normal profile, so it refuses to run outside CI
unless you pass --on-this-mac. .github/workflows/compare.yml runs it on GitHub's Macs.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import http.server
import json
import os
import queue
import random
import shlex
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.memory import _read_pid_memory_darwin  # noqa: E402
from benchmarks.workload_server import APP_PAGE_HTML, QuietHTTPServer  # noqa: E402

# Firefox's welcome screen asks to accept terms, which a test must not do for anybody. Until then it
# ignores keys and clicks, so those columns stay empty; LibreWolf is the same engine without it.
# Plain Chromium shares FastChrome's Keychain entry, so macOS stops it to ask for a password.
# Vivaldi and Zen do not open pages before their setup is finished, and Orion does not survive one.
BROWSERS = {
    "FastChrome": "FastChrome.app",
    "Safari": "Safari.app",
    "Chrome": "Google Chrome.app",
    "Edge": "Microsoft Edge.app",
    "Firefox": "Firefox.app",
    "Brave": "Brave Browser.app",
    "Opera": "Opera.app",
    "Helium": "Helium.app",
    "LibreWolf": "LibreWolf.app",
    "DuckDuckGo": "DuckDuckGo.app",
}
SITES = 40
KEYS = {"t": 17, "v": 9, "return": 36, "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "escape": 53}

REPORT = """<script>
(() => {
  const tell = (what) => fetch(`/seen?what=${what}&page=${encodeURIComponent(location.pathname + location.search)}`,
                               {method: "POST", keepalive: true});
  const onScreen = (what) => requestAnimationFrame(() => setTimeout(() => tell(what)));
  addEventListener("load", () => onScreen("painted"));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) onScreen("shown"); });
  window.go = (url) => { tell("leaving"); location.href = url; };
})();
</script>"""

# Something like a news article: styles, scripts and pictures that each take a moment to arrive.
ARTICLE = ("<!DOCTYPE html><meta charset=utf-8><title>Article</title>"
           + "".join(f'<link rel=stylesheet href="/asset/{i}.css?{{run}}">' for i in range(4))
           + "".join(f'<script src="/asset/{i}.js?{{run}}"></script>' for i in range(8))
           + REPORT + "<h1>Article</h1>"
           + "".join(f'<p>{"All the news that fits. " * 40}</p><img src="/asset/{i}.svg?{{run}}" width=300 height=200>'
                     for i in range(30)))
SCRIPT = "".join(f"function f{{n}}_{i}(a){{let s=0;for(let i=0;i<a.length;i++)s+=a[i]*{i};return s}};f{{n}}_{i}([1,2,3]);\n"
                 .replace("{n}", "N") for i in range(700))
LATENCY = 0.02
# How long a typical site takes to start answering.
SERVER_THINKS = 0.15
FAVOURITE = 20


class Pages(QuietHTTPServer):
    """Serves the test pages and collects what they report."""

    speedometer: Path | None = None
    shot: Callable[[str], None] = staticmethod(lambda name: None)

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.port = self.server_address[1]
        self.seen: queue.Queue[tuple[float, str, str]] = queue.Queue()
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def url(self, site: int, path: str) -> str:
        return f"http://app-{site:02d}.localhost:{self.port}{path}"

    def forget(self) -> None:
        with contextlib.suppress(queue.Empty):
            while True:
                self.seen.get_nowait()

    def wait(self, match: Callable[[str, str], bool], timeout: float) -> tuple[float, str]:
        """Returns when a matching report arrived, and from which page."""
        deadline = time.perf_counter() + timeout
        while (left := deadline - time.perf_counter()) > 0:
            with contextlib.suppress(queue.Empty):
                at, what, page = self.seen.get(timeout=left)
                if match(what, page):
                    return at, page
        raise TimeoutError


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Pages

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        now = time.perf_counter()
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.put((now, q["what"][0], q["page"][0]))
        self.answer(b"", "text/plain", 204)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/app/"):
            html = APP_PAGE_HTML.format(app_id=int(path.split("/")[2]))
            self.answer(html.replace("</head>", REPORT + "</head>").encode())
        elif path == "/article":
            time.sleep(LATENCY)
            self.answer(ARTICLE.replace("{run}", self.path).encode())
        elif path == "/light":
            self.answer(f"<!DOCTYPE html><title>Light</title>{REPORT}<h1>Hello</h1>".encode())
        elif path in ("/", "/next"):
            time.sleep(SERVER_THINKS)
            self.answer(f"<!DOCTYPE html><title>Favourite</title>{REPORT}<h1>Hello again</h1>".encode())
        elif path == "/click":
            query = urllib.parse.urlsplit(self.path).query
            self.answer(f'<!DOCTYPE html><title>Click</title>{REPORT}<a href="/next?{query}" '
                        f'style="position:fixed;inset:0">Click anywhere</a>'.encode())
        elif path.startswith("/asset/"):
            time.sleep(LATENCY)
            name, kind = path[7:].split(".")
            if kind == "js":
                self.answer(SCRIPT.replace("fN", f"f{name}").encode(), "text/javascript")
            elif kind == "css":
                self.answer("".join(f".c{name}-{i}{{color:#{i:03x}}}" for i in range(900)).encode(), "text/css")
            else:
                self.answer(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 6"><rect width="9" height="6" '
                            f'fill="hsl({int(name) * 12},60%,50%)"/></svg>'.encode(), "image/svg+xml")
        elif self.server.speedometer and path.startswith("/speedometer/"):
            self.speedometer(urllib.parse.unquote(path.removeprefix("/speedometer/")) or "index.html")
        else:
            self.answer(b"", "text/plain", 404)

    def speedometer(self, name: str) -> None:
        root = self.server.speedometer
        assert root is not None
        file = (root / name).resolve()
        if file.is_dir():
            file /= "index.html"
        if not file.is_relative_to(root) or not file.is_file():
            return self.answer(b"", "text/plain", 404)
        body = file.read_bytes()
        if name == "index.html":
            body += b"""<script>setInterval(() => {
              const score = document.querySelector("#result-number")?.textContent;
              if (score && !window.told) { window.told = true; fetch("/seen?what=score&page=" + score, {method: "POST"}); }
            }, 500)</script>"""
        kinds = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript",
                 ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json", ".png": "image/png"}
        return self.answer(body, kinds.get(file.suffix, "application/octet-stream"))

    def answer(self, body: bytes, kind: str = "text/html; charset=utf-8", status: int = 200) -> None:
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(status)
            if status != 204:
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)


# ------------------------------------------------------------ macOS

objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
events = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
objc.sel_registerName.argtypes = objc.objc_getClass.argtypes = [ctypes.c_char_p]
events.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
events.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
events.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
events.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
events.CFRelease.argtypes = [ctypes.c_void_p]
events.CGEventKeyboardSetUnicodeString.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_char_p]
events.CGMainDisplayID.restype = ctypes.c_uint32
events.CGDisplayPixelsWide.restype = events.CGDisplayPixelsHigh.restype = ctypes.c_size_t


class Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


events.CGEventCreateMouseEvent.restype = ctypes.c_void_p
events.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, Point, ctypes.c_uint32]
events.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
DISPLAY = events.CGMainDisplayID()
CENTRE = (events.CGDisplayPixelsWide(DISPLAY) / 2, events.CGDisplayPixelsHigh(DISPLAY) / 2)


def send(obj: int, sel: str, *args: Any, returns: Any = ctypes.c_void_p) -> Any:
    kinds = [ctypes.c_int if isinstance(a, int) else ctypes.c_void_p for a in args]
    call = ctypes.CFUNCTYPE(returns, ctypes.c_void_p, ctypes.c_void_p, *kinds)(("objc_msgSend", objc))
    return call(obj, objc.sel_registerName(sel.encode()), *args)


def press(key: str, cmd: bool = False) -> None:
    for down in (True, False):
        ev = events.CGEventCreateKeyboardEvent(None, KEYS[key], down)
        events.CGEventSetFlags(ev, 0x100000 if cmd else 0)
        events.CGEventPost(0, ev)
        events.CFRelease(ev)


def type_text(text: str, gap: float) -> None:
    for char in text:
        for down in (True, False):
            ev = events.CGEventCreateKeyboardEvent(None, 0, down)
            events.CGEventSetFlags(ev, 0)
            events.CGEventKeyboardSetUnicodeString(ev, 1, ctypes.c_wchar_p(char).value.encode("utf-16-le"))
            events.CGEventPost(0, ev)
            events.CFRelease(ev)
        time.sleep(gap)


def mouse(kind: int) -> None:
    """1 = press, 2 = let go, 5 = move, all in the middle of the screen."""
    ev = events.CGEventCreateMouseEvent(None, kind, Point(*CENTRE), 0)
    # Otherwise the Cmd of an earlier Cmd+V sticks, and the link opens in a tab behind this one.
    events.CGEventSetFlags(ev, 0)
    if kind != 5:
        events.CGEventSetIntegerValueField(ev, 1, 1)  # a single click; browsers ignore a press without a count
    events.CGEventPost(0, ev)
    events.CFRelease(ev)


responsible = ctypes.CDLL(None).responsibility_get_pid_responsible_for_pid


@dataclass
class App:
    name: str
    path: Path
    flags: list[str]

    def open(self, url: str) -> None:
        extra = ["--args", *self.flags] if self.flags else []  # only count when this starts the app
        subprocess.run(["open", "-a", str(self.path), url, *extra], check=True)

    def processes(self) -> dict[int, int]:
        """Every process working for this app, WebKit's shared services included: pid -> resident KB."""
        rows = [line.split(None, 3) for line in subprocess.run(
            ["ps", "-axo", "pid=,ppid=,rss=,comm="], capture_output=True, text=True).stdout.splitlines()]
        procs = {int(r[0]): (int(r[1]), int(r[2]), r[3]) for r in rows}
        inside = [f"{self.path}/", f"{self.path.resolve()}/"]
        mine = {p for p, (_, _, exe) in procs.items() if any(exe.startswith(i) for i in inside)}
        while more := {p for p, (parent, _, _) in procs.items() if p not in mine and
                       (parent in mine or responsible(p) in mine)}:
            mine |= more
        return {p: procs[p][1] for p in mine}

    def main_pid(self) -> int | None:
        exe = f"{self.path}/Contents/MacOS/"
        out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True).stdout
        pids = [int(line.split(None, 1)[0]) for line in out.splitlines()
                if exe in line.split(None, 1)[1][:len(exe) + 1] and "--type=" not in line]
        return min(pids) if pids else None

    def memory_mb(self) -> float:
        return sum(_read_pid_memory_darwin(pid, rss)[0] for pid, rss in self.processes().items()) / 2**20

    def quit(self) -> None:
        """The way Cmd-Q does it."""
        for _ in range(3):
            if (pid := self.main_pid()) is None:
                break
            cls = objc.objc_getClass(b"NSRunningApplication")
            if app := send(cls, "runningApplicationWithProcessIdentifier:", pid):
                send(app, "terminate", returns=ctypes.c_bool)
            for _ in range(50):
                if self.main_pid() is None:
                    break
                time.sleep(0.1)
        for pid in self.processes():
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, 9)
        time.sleep(1.5)


# ------------------------------------------------------------ what is measured


def painted(page: str) -> Callable[[str, str], bool]:
    return lambda what, where: what in ("painted", "shown") and where == page


def everyday(app: App, srv: Pages, out: dict[str, list[float]], run: str) -> None:
    def timed(metric: str, page: str, act: Callable[[], object], timeout: float = 20) -> None:
        srv.forget()
        start = time.perf_counter()
        act()
        try:
            out[metric].append((srv.wait(painted(page), timeout)[0] - start) * 1000)
        except TimeoutError:
            out[metric].append(float("inf"))

    page = f"/light?{run}"
    timed("launch", page, lambda: app.open(srv.url(0, page)), 40)
    time.sleep(3)
    # Tabs 2 to 5 (or later, for browsers that open a page of their own).
    for i in range(1, 5):
        page = f"/app/{i}?{run}"
        timed("link", page, lambda: app.open(srv.url(i, page)))
        time.sleep(0.7)

    def new_tab_and_go() -> None:
        press("t", cmd=True)
        press("v", cmd=True)
        press("return")

    for i in range(5, 8):
        page = f"/app/{i}?{run}"
        subprocess.run(["pbcopy"], input=srv.url(i, page).encode(), check=True)
        time.sleep(0.4)
        timed("new tab", page, new_tab_and_go, 6)
        time.sleep(0.7)
    for n in ("3", "5", "4", "6", "3", "6"):
        srv.forget()
        start = time.perf_counter()
        press(n, cmd=True)
        try:
            out["switch"].append((srv.wait(lambda what, _: what in ("shown", "painted"), 5)[0] - start) * 1000)
        except TimeoutError:
            out["switch"].append(float("inf"))
        time.sleep(0.5)
    for i in range(3):
        page = f"/article?{run}-{i}"
        timed("page load", page, lambda: app.open(srv.url(10 + i, page)))
        time.sleep(0.5)

    def let_go() -> None:
        mouse(2)

    for i in range(3):
        srv.forget()
        page = f"/click?{run}-{i}"
        app.open(srv.url(14, page))
        with contextlib.suppress(TimeoutError):
            srv.wait(painted(page), 10)
        time.sleep(0.5)
        mouse(5)
        time.sleep(0.1)
        mouse(1)
        time.sleep(0.09)  # how long a click takes
        timed("click a link", f"/next?{run}-{i}", let_go, 6)
        time.sleep(0.4)
    if run.startswith("0-"):
        press("t", cmd=True)
        time.sleep(0.5)
        type_text("app-", 0.08)
        time.sleep(0.5)
        srv.shot(f"typing-{app.name}")
        press("escape")
    for _ in range(3):
        press("t", cmd=True)
        time.sleep(0.5)
        type_text(f"app-{FAVOURITE}", 0.08)
        time.sleep(0.3)
        timed("favourite site", "/", lambda: press("return"), 6)
        time.sleep(0.5)


def memory(app: App, srv: Pages, out: dict[str, list[float]], run: str) -> None:
    """Opens pages one after another like a morning's work. Reads memory soon after the last one, and
    again once the browser had time to put tabs to sleep or clean up. FastChrome starts after two
    minutes, others may take longer. Then goes back to an old tab, which is where sleeping costs time."""
    count = 0
    for want in (1, 10, 30):
        while count < want:
            page = f"/app/{count}?{run}"
            srv.forget()
            app.open(srv.url(count, page))
            with contextlib.suppress(TimeoutError):
                srv.wait(painted(page), 20)
            count += 1
            time.sleep(1)
        time.sleep(20)
        out[f"{want} tabs, busy"].append(app.memory_mb())
        time.sleep(130)
        out[f"{want} tabs, at rest"].append(app.memory_mb())
    srv.forget()
    start = time.perf_counter()
    press("3", cmd=True)
    with contextlib.suppress(TimeoutError):
        out["back to an old tab"].append((srv.wait(lambda what, _: what in ("shown", "painted"), 20)[0] - start) * 1000)


def speedometer(app: App, srv: Pages, out: dict[str, list[float]], run: str) -> None:
    srv.forget()
    app.open(srv.url(0, "/light"))
    time.sleep(5)
    app.open(srv.url(0, f"/speedometer/index.html?startAutomatically&{run}"))
    try:
        out["speedometer"].append(float(srv.wait(lambda what, _: what == "score", 400)[1]))
    except TimeoutError:
        print(f"{app.name}: Speedometer did not finish", flush=True)


KINDS: dict[str, tuple[Callable[..., None], list[str]]] = {
    "everyday": (everyday, ["launch", "link", "new tab", "switch", "page load", "click a link", "favourite site"]),
    "memory": (memory, [f"{n} tabs, {when}" for n in (1, 10, 30) for when in ("busy", "at rest")] + ["back to an old tab"]),
    "speedometer": (speedometer, ["speedometer"]),
}


def report(data: dict[str, dict[str, list[float]]]) -> str:
    metrics = list(next(iter(data.values())))
    rows = ["| Browser | " + " | ".join(metrics) + " |", "|---|" + "---:|" * len(metrics)]
    best = metrics[0]
    order = sorted(data, key=lambda b: statistics.median(data[b][best] or [float("inf")]), reverse=best == "speedometer")
    for name in order:
        cells = [f"{statistics.median(v):,.1f}" if v else "no result" for v in data[name].values()]
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=KINDS)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--only", help="comma-separated browser names")
    ap.add_argument("--variant", action="append", default=[], metavar="'NAME --flag ...'",
                    help="also measure FastChrome started with these flags")
    ap.add_argument("--fastchrome-app", type=Path, default=Path("dist/FastChrome.app"))
    ap.add_argument("--speedometer-dir", type=Path)
    ap.add_argument("--screenshots", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--on-this-mac", action="store_true", help="yes, take over my keyboard and my browsers")
    args = ap.parse_args()
    if not (os.environ.get("CI") or args.on_this_mac):
        ap.error("this drives your real browsers with real keystrokes; pass --on-this-mac if you mean it")

    chosen = args.only.split(",") if args.only else list(BROWSERS)
    apps = []
    for name in chosen:
        path = args.fastchrome_app.resolve() if name == "FastChrome" else Path("/Applications") / BROWSERS[name]
        flags = ["--no-first-run"] if name == "Edge" else []  # its welcome window blocks everything
        apps.append(App(name, path, flags)) if path.is_dir() else print(f"{name}: not installed")
    for variant in args.variant:
        name, *flags = shlex.split(variant)
        apps.append(App(name, args.fastchrome_app.resolve(), flags))
    srv = Pages()
    srv.speedometer = args.speedometer_dir.resolve() if args.speedometer_dir else None
    measure, metrics = KINDS[args.kind]
    data: dict[str, dict[str, list[float]]] = {a.name: {m: [] for m in metrics} for a in apps}

    def shot(name: str) -> None:
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            subprocess.run(["screencapture", "-x", str(args.screenshots / f"{name}.png")], check=False)

    srv.shot = shot
    # The first launch creates a profile and shows welcome screens. Nobody waits for that every day.
    def prepare(app: App) -> None:
        app.open(srv.url(0, "/light?first"))
        time.sleep(12)
        shot(f"first-{app.name}")
        app.quit()
        app.open(srv.url(0, "/light?second"))
        time.sleep(5)
        for _ in range(5 if args.kind == "everyday" else 0):  # makes it a favourite
            press("t", cmd=True)
            time.sleep(0.6)
            type_text(srv.url(FAVOURITE, "/"), 0.005)
            press("return")
            time.sleep(1.2)
        app.quit()

    def one_round(app: App, round_: int) -> None:
        if args.kind == "everyday":  # puts the files in the disk cache, for all alike
            app.open(srv.url(0, "/light?warm"))
            time.sleep(4)
        app.quit()
        measure(app, srv, data[app.name], f"{round_}-{random.random()}")
        if round_ == 0:
            shot(f"end-{app.name}")
        app.quit()
        print(app.name, {m: round(v[-1], 1) for m, v in data[app.name].items() if v}, flush=True)

    def survives(app: App, step: Callable[..., None], *more: Any) -> bool:
        try:
            step(app, *more)
        except (subprocess.CalledProcessError, ValueError) as e:
            print(f"{app.name} dropped out: {e}", flush=True)
            app.quit()
            return False
        return True

    apps = [app for app in apps if survives(app, prepare)]
    for round_ in range(args.rounds):
        for app in random.sample(apps, len(apps)):
            survives(app, one_round, round_)
    table = report(data)
    print("\n" + table)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(summary).open("a").write(f"## {args.kind}\n\n{table}\n")
    if args.out:
        args.out.write_text(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
