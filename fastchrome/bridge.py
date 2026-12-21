"""Token-authenticated localhost-only Welcome, Settings & Chrome Importer bridge.

Runs on a tiny stdlib thread inside the FastChrome launcher (<1 MB RAM, 0% idle CPU):
  - Strictly bound to 127.0.0.1 on an ephemeral port
  - Protected by a per-launch 192-bit random bearer/query token (no cross-origin web access)
  - Auto-scans installed Chrome/Brave/Arc/Edge/Vivaldi profiles
  - Stages imports safely and triggers a clean atomic swap + instant relaunch
"""

from __future__ import annotations

import http.server
import json
import secrets
import shutil
import socketserver
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .importer import import_from_chrome, scan_all_browser_profiles


WELCOME_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>FastChrome — Welcome &amp; Chrome Importer</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #070b14;
      --card: #111827;
      --card-hover: #172133;
      --border: #1f2937;
      --fire: #f97316;
      --red: #ef4444;
      --green: #10b981;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top, rgba(249,115,22,0.14), transparent 45%), var(--bg);
      color: var(--text);
      display: flex;
      justify-content: center;
      padding: 40px 20px;
    }
    .wrap { width: 100%; max-width: 720px; }
    .hero {
      display: flex;
      align-items: center;
      gap: 18px;
      margin-bottom: 24px;
    }
    .hero img { width: 72px; height: 72px; border-radius: 16px; }
    .hero h1 { margin: 0; font-size: 28px; font-weight: 800; letter-spacing: -0.4px; }
    .hero p { margin: 4px 0 0; color: var(--muted); font-size: 14px; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 22px; }
    .pill {
      font-size: 11.5px; font-weight: 600; padding: 5px 10px; border-radius: 999px;
      background: rgba(16,185,129,0.12); color: var(--green);
      border: 1px solid rgba(16,185,129,0.3);
    }
    .panel {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
      margin-bottom: 16px;
    }
    .panel-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 14px;
      gap: 12px;
      flex-wrap: wrap;
    }
    .panel h2 { margin: 0; font-size: 17px; font-weight: 700; }
    .toggle-lbl {
      display: flex; align-items: center; gap: 8px;
      font-size: 13px; color: var(--text); cursor: pointer; user-select: none;
    }
    .toggle-lbl input { width: 16px; height: 16px; accent-color: var(--fire); }
    .list { display: flex; flex-direction: column; gap: 10px; }
    .prof {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 14px;
      padding: 14px;
      border-radius: 10px;
      background: #0b1120;
      border: 1px solid var(--border);
    }
    .prof:hover { border-color: #334155; background: var(--card-hover); }
    .prof-title { font-weight: 700; font-size: 14.5px; }
    .prof-sub { font-size: 12px; color: var(--muted); margin-top: 3px; }
    .tags { display: flex; gap: 6px; margin-top: 6px; }
    .tag {
      font-size: 10.5px; padding: 2px 7px; border-radius: 6px;
      background: #1e293b; color: #cbd5e1;
    }
    .tag-top {
      background: rgba(249,115,22,0.18); color: #fdba74; border: 1px solid rgba(249,115,22,0.4); font-weight: 700;
    }
    .rank-note {
      font-size: 11.5px; color: var(--muted); font-weight: 500; margin-left: 8px;
    }
    .btn {
      border: none;
      border-radius: 9px;
      padding: 10px 16px;
      font-weight: 700;
      font-size: 13px;
      cursor: pointer;
      white-space: nowrap;
      background: linear-gradient(135deg, var(--fire), var(--red));
      color: #fff;
    }
    .btn:hover { filter: brightness(1.1); }
    .btn:disabled { opacity: 0.55; cursor: wait; }
    .btn-ghost {
      background: transparent;
      border: 1px solid var(--border);
      color: var(--muted);
      padding: 9px 14px;
    }
    .btn-ghost:hover { color: var(--text); border-color: #475569; }
    .status {
      margin-top: 12px;
      padding: 12px 14px;
      border-radius: 10px;
      font-size: 13px;
      display: none;
    }
    .status.ok { display: block; background: rgba(16,185,129,0.14); border: 1px solid rgba(16,185,129,0.4); color: #a7f3d0; }
    .status.err { display: block; background: rgba(239,68,68,0.14); border: 1px solid rgba(239,68,68,0.4); color: #fecaca; }
    .status.info { display: block; background: rgba(249,115,22,0.14); border: 1px solid rgba(249,115,22,0.4); color: #fed7aa; }
    .footer-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-top: 8px;
      font-size: 12px;
      color: var(--muted);
    }
    .empty { color: var(--muted); font-size: 13px; padding: 12px 0; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <img src="/logo.png?token=__TOKEN__" alt="FastChrome" />
      <div>
        <h1>Welcome to FastChrome</h1>
        <p>Maximum speed + O(1) infinite-tab memory efficiency + full Site Isolation — already enabled.</p>
      </div>
    </div>

    <div class="pills">
      <span class="pill">⚡ SkiaGraphite Metal</span>
      <span class="pill">🧊 O(1) 100-Tab RAM Shield</span>
      <span class="pill">🛡️ Full Site Isolation ON</span>
      <span class="pill">🚫 80-Rule C++ Tracker Blocker</span>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2>Import from Existing Browser <span class="rank-note">· Ranked by time &amp; recent usage</span></h2>
        <label class="toggle-lbl" title="macOS shows 2 Keychain prompts (Chrome &amp; FastChrome) to securely re-encrypt login cookies">
          <input type="checkbox" id="includeCookies" checked />
          Import Login Cookies (2 macOS Keychain prompts: Chrome → FastChrome)
        </label>
      </div>
      <div id="profilesList" class="list">
        <div class="empty">Scanning Chrome, Brave, Arc, Edge, and Vivaldi profiles...</div>
      </div>
      <div id="statusBox" class="status"></div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2>🔥 Browser Appearance</h2>
        <label class="toggle-lbl">
          <input type="checkbox" id="flamesThemeToggle" checked />
          FastChrome Flames Theme (default — easily customizable anytime)
        </label>
      </div>
      <div class="prof-sub" style="margin:0;">
        Toggling this applies immediately via a quick relaunch, or install any Chrome Web Store / Chromium theme in <code>chrome://settings/appearance</code>.
      </div>
    </div>

    <div class="footer-bar">
      <span>Tip: You can reopen this anytime from the 🔥 FastChrome toolbar icon → <strong>Settings &amp; Import</strong>.</span>
      <button class="btn btn-ghost" id="skipBtn">Skip &amp; Start Browsing →</button>
    </div>
  </div>

  <script>
    const TOKEN = "__TOKEN__";
    const listEl = document.getElementById("profilesList");
    const statusEl = document.getElementById("statusBox");
    const cookiesCb = document.getElementById("includeCookies");
    const themeCb = document.getElementById("flamesThemeToggle");

    function showStatus(kind, msg) {
      statusEl.className = "status " + kind;
      statusEl.textContent = msg;
    }

    async function loadProfiles() {
      try {
        const res = await fetch(`/api/profiles?token=${encodeURIComponent(TOKEN)}`);
        const data = await res.json();
        if (typeof data.flames_theme === "boolean") {
          themeCb.checked = data.flames_theme;
        }
        const profiles = data.profiles || [];
        if (!profiles.length) {
          listEl.innerHTML = '<div class="empty">No existing Chrome/Brave/Arc/Edge profiles were detected on this machine.</div>';
          return;
        }
        listEl.innerHTML = "";
        for (const p of profiles) {
          const row = document.createElement("div");
          row.className = "prof";
          const emailLine = p.user ? ` · ${p.user}` : "";
          const activePart = p.active_label ? ` · ${p.active_label}` : "";
          const tags = [];
          if (p.rank === 1) tags.push('<span class="tag tag-top">🔥 #1 Most Used</span>');
          if (p.has_cookies) tags.push('<span class="tag">Login Cookies</span>');
          if (p.has_bookmarks) tags.push('<span class="tag">Bookmarks</span>');
          if (p.history_mb > 0) tags.push(`<span class="tag">${p.history_mb} MB History</span>`);

          row.innerHTML = `
            <div>
              <div class="prof-title">${p.browser_name} — ${p.profile_name}</div>
              <div class="prof-sub">Folder: ${p.profile_dir}${emailLine}${activePart}</div>
              <div class="tags">${tags.join("")}</div>
            </div>
          `;
          const btn = document.createElement("button");
          btn.className = "btn";
          btn.textContent = "🔥 Import & Relaunch";
          btn.addEventListener("click", () => runImport(p, btn));
          row.appendChild(btn);
          listEl.appendChild(row);
        }
      } catch (err) {
        showStatus("err", "Failed to scan local browser profiles: " + err);
      }
    }

    async function runImport(profile, btn) {
      const includeCookies = cookiesCb.checked;
      document.querySelectorAll(".btn").forEach((b) => (b.disabled = true));
      showStatus(
        "info",
        includeCookies
          ? `Importing ${profile.browser_name} (${profile.profile_name})... Approve the macOS Keychain prompt if it appears.`
          : `Importing bookmarks, history & storage from ${profile.browser_name} (${profile.profile_name})...`
      );
      try {
        const res = await fetch(`/api/import?token=${encodeURIComponent(TOKEN)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            browser_id: profile.browser_id,
            profile_dir: profile.profile_dir,
            include_cookies: includeCookies,
          }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          throw new Error(data.error || "Import failed");
        }
        showStatus(
          "ok",
          `Imported: ${(data.copied_items || []).join(", ")}. Applying cleanly and relaunching FastChrome right now...`
        );
      } catch (err) {
        showStatus("err", String(err));
        document.querySelectorAll(".btn").forEach((b) => (b.disabled = false));
      }
    }

    themeCb.addEventListener("change", async () => {
      showStatus("info", "Updating FastChrome Flames theme and relaunching...");
      try {
        await fetch(`/api/theme?token=${encodeURIComponent(TOKEN)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: themeCb.checked }),
        });
      } catch (err) {
        showStatus("err", String(err));
      }
    });

    document.getElementById("skipBtn").addEventListener("click", async () => {
      try {
        await fetch(`/api/complete-onboarding?token=${encodeURIComponent(TOKEN)}`, { method: "POST" });
      } catch (_) {}
      window.location.href = "about:blank";
    });

    loadProfiles();
  </script>
</body>
</html>
"""


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class LocalControlBridge:
    """Secure localhost-only bridge serving FastChrome Welcome, Settings & Profile Importer."""

    def __init__(
        self,
        user_data_dir: Path,
        logo_path: Path,
        on_request_relaunch: Callable[[Path | None], None] | None = None,
        home_override: Path | None = None,
        get_live_stats: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.user_data_dir = user_data_dir
        self.logo_path = logo_path
        self.on_request_relaunch = on_request_relaunch
        self.home_override = home_override
        self.get_live_stats = get_live_stats
        self.token = secrets.token_urlsafe(24)

        bridge = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def _check_auth(self, parsed_url: Any) -> bool:
                qs = parse_qs(parsed_url.query)
                tok = (qs.get("token") or [""])[0]
                return secrets.compare_digest(tok, bridge.token)

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if not self._check_auth(parsed):
                    self._send_json(403, {"ok": False, "error": "Invalid session token"})
                    return

                if parsed.path in ("/welcome", "/settings", "/"):
                    html = WELCOME_HTML.replace("__TOKEN__", bridge.token).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(html)
                elif parsed.path == "/logo.png":
                    if bridge.logo_path.is_file():
                        data = bridge.logo_path.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    else:
                        self.send_response(404)
                        self.end_headers()
                elif parsed.path == "/api/stats":
                    stats = bridge.get_live_stats() if bridge.get_live_stats else {}
                    self._send_json(200, {"ok": True, **stats})
                elif parsed.path == "/api/profiles":
                    profiles = scan_all_browser_profiles(home=bridge.home_override)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "profiles": profiles,
                            "flames_theme": bridge.is_flames_theme_enabled(),
                        },
                    )
                else:
                    self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if not self._check_auth(parsed):
                    self._send_json(403, {"ok": False, "error": "Invalid session token"})
                    return

                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                except json.JSONDecodeError:
                    self._send_json(400, {"ok": False, "error": "Invalid JSON"})
                    return

                if parsed.path == "/api/complete-onboarding":
                    bridge.mark_onboarded()
                    self._send_json(200, {"ok": True})
                    return

                if parsed.path == "/api/theme":
                    enabled = bool(payload.get("enabled", True))
                    bridge.set_flames_theme_enabled(enabled)
                    self._send_json(200, {"ok": True, "flames_theme": enabled})
                    if bridge.on_request_relaunch is not None:
                        threading.Timer(0.06, bridge.on_request_relaunch, args=(None,)).start()
                    return

                if parsed.path == "/api/import":
                    browser_id = str(payload.get("browser_id") or "chrome")
                    profile_dir = str(payload.get("profile_dir") or "Default")
                    include_cookies = bool(payload.get("include_cookies", True))
                    staged_dir = bridge.user_data_dir / ".fastchrome_staged_import"
                    if staged_dir.exists():
                        shutil.rmtree(staged_dir, ignore_errors=True)
                    try:
                        report = import_from_chrome(
                            dest_user_data_dir=staged_dir,
                            chrome_profile_folder=profile_dir,
                            include_cookies=include_cookies,
                            browser_id=browser_id,
                        )
                        bridge.mark_onboarded()
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "copied_items": report.copied_items,
                                "cookies_reencrypted": report.cookies_reencrypted,
                                "cookies_skipped": report.cookies_skipped,
                                "relaunching": bridge.on_request_relaunch is not None,
                            },
                        )
                        if bridge.on_request_relaunch is not None:
                            threading.Timer(0.06, bridge.on_request_relaunch, args=(staged_dir,)).start()
                    except Exception as exc:
                        if staged_dir.exists():
                            shutil.rmtree(staged_dir, ignore_errors=True)
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                self._send_json(404, {"ok": False, "error": "Not found"})

        self._server = _ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, name="fastchrome-bridge", daemon=True)

    @property
    def welcome_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/welcome?token={self.token}"

    @property
    def stats_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/stats?token={self.token}"

    @property
    def onboarded_marker(self) -> Path:
        return self.user_data_dir / ".fastchrome_onboarded"

    def is_first_run(self) -> bool:
        return not self.onboarded_marker.exists()

    @property
    def no_theme_marker(self) -> Path:
        return self.user_data_dir / ".fastchrome_no_theme"

    def is_flames_theme_enabled(self) -> bool:
        return not self.no_theme_marker.exists()

    def set_flames_theme_enabled(self, enabled: bool) -> None:
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        if enabled:
            if self.no_theme_marker.exists():
                self.no_theme_marker.unlink()
        else:
            self.no_theme_marker.write_text("1\n", encoding="utf-8")

    def mark_onboarded(self) -> None:
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.onboarded_marker.write_text("1\n", encoding="utf-8")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
