"""Starts a browser on a throwaway profile and drives it. Shared by the benchmarks and the tests.

FastChrome is always started through its real launcher, so what is measured and tested is what
ships. Only this harness asks for a debugging port; the product never opens one.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from benchmarks.cdp import CDPClient, CDPError, wait_for_cdp
from benchmarks.memory import measure_process_tree

REPO_ROOT = Path(__file__).resolve().parent.parent
FASTCHROME = Path(os.environ.get("FASTCHROME_BIN", REPO_ROOT / "target/release/fastchrome"))
QUIET = ["--no-first-run", "--no-default-browser-check"]


def _find(mac: list[str], linux: list[str]) -> str | None:
    if platform.system() == "Darwin":
        paths = [p for app in mac for p in (Path("/Applications") / app, Path.home() / "Applications" / app)]
        return next((str(p) for p in paths if p.is_file()), None)
    return next(filter(None, map(shutil.which, linux)), None)


CHROMIUM = os.environ.get("FASTCHROME_CHROMIUM_BIN") or _find(
    ["Chromium.app/Contents/MacOS/Chromium"], ["ungoogled-chromium", "chromium", "chromium-browser"]
)
CHROME = _find(["Google Chrome.app/Contents/MacOS/Google Chrome"], ["google-chrome", "google-chrome-stable"])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def fastchrome_command(*args: str) -> list[str]:
    assert CHROMIUM is not None, "Chromium is not installed"
    if not FASTCHROME.is_file():
        raise FileNotFoundError(f"{FASTCHROME} is missing. Run: cargo build --release")
    return [str(FASTCHROME), "--binary", CHROMIUM, "--no-onboarding", *args]


class Browser:
    """One headless browser process tree. Its profile is new and thrown away, unless you pass one."""

    def __init__(self, command: list[str], url: str = "about:blank", env: dict[str, str] | None = None,
                 profile: str | None = None) -> None:
        self.keep_profile = profile is not None
        self.dir = profile or tempfile.mkdtemp(prefix="fastchrome-run-")
        self.port = free_port()
        # FastChrome's launcher takes --profile-dir; every Chromium takes --user-data-dir.
        ours = command[0] == str(FASTCHROME)
        where = ["--profile-dir", self.dir] if ours else [f"--user-data-dir={self.dir}", *QUIET]
        self.command = [*command, *where, f"--remote-debugging-port={self.port}", "--headless=new",
                        "--window-size=1280,800"]
        if platform.system() == "Linux":
            self.command.append("--no-sandbox")  # CI containers have no user namespaces
        self.started = time.perf_counter()
        self.proc = subprocess.Popen(
            [*self.command, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env
        )
        try:
            self.cdp = CDPClient(wait_for_cdp(self.port, timeout=30)["webSocketDebuggerUrl"], timeout=30)
        except Exception:
            self.close()
            raise

    def __enter__(self) -> "Browser":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if hasattr(self, "cdp"):
            self.cdp.close()
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        if not self.keep_profile:
            shutil.rmtree(self.dir, ignore_errors=True)

    # ------------------------------------------------------------ targets

    def targets(self, kind: str) -> list[dict[str, Any]]:
        infos = self.cdp.call("Target.getTargets")["targetInfos"]
        return [t for t in infos if t["type"] == kind]

    def attach(self, target_id: str) -> str:
        """Returns a session id to pass to `js` and `call`."""
        return str(self.cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"])

    def first_page(self) -> str:
        return self.attach(self.targets("page")[0]["targetId"])

    def new_tab(self, url: str, background: bool = False) -> str:
        """Returns the target id."""
        return str(self.cdp.call("Target.createTarget", {"url": url, "background": background})["targetId"])

    def js(self, session: str, expr: str) -> Any:
        res = self.cdp.call(
            "Runtime.evaluate",
            {"expression": expr, "awaitPromise": True, "returnByValue": True, "userGesture": True},
            session,
        )
        if "exceptionDetails" in res:
            raise CDPError(json.dumps(res["exceptionDetails"])[:600])
        return res.get("result", {}).get("value")

    def until(self, session: str, expr: str, timeout: float = 30.0) -> Any:
        """Polls until `expr` is truthy. Errors while a page is being replaced are expected."""

        def check() -> Any:
            with contextlib.suppress(CDPError):
                return self.js(session, expr)

        return wait_for(check, expr, timeout, gap=0.002)

    # ------------------------------------------------------------ measuring

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self.started) * 1000

    def memory_mb(self) -> float:
        """Median of three readings of the whole process tree."""
        readings = []
        for _ in range(3):
            readings.append(measure_process_tree(self.proc.pid, self.dir).phys_mb)
            time.sleep(0.2)
        return sorted(readings)[1]


def wait_for(cond: Callable[[], Any], what: str, timeout: float = 10.0, gap: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if val := cond():
            return val
        time.sleep(gap)
    raise AssertionError(f"timed out waiting for {what}")
