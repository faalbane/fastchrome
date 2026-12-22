"""Deterministic multi-origin local web-app server for reproducible browser benchmarks.

Uses `app-<N>.localhost:<port>` hostnames (which Chromium resolves natively to
127.0.0.1 per RFC 6761) so every tab is treated as a distinct site origin —
exercising Chromium's real Site Isolation and multi-process renderer architecture.
"""

from __future__ import annotations

import http.server
import socketserver
import threading


APP_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Workload App #{app_id}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, sans-serif;
      background: #0f172a; color: #e2e8f0; padding: 16px;
    }}
    header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
    canvas {{ width: 100%; max-width: 800px; height: 220px; border-radius: 8px; display: block; margin-bottom: 16px; }}
    .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }}
    .card {{
      background: #1e293b; border: 1px solid #334155; border-radius: 6px; padding: 8px;
      font-size: 12px; display: flex; align-items: center; gap: 8px;
    }}
    .badge {{ background: #10b981; color: #022c22; padding: 2px 6px; border-radius: 999px; font-weight: 700; }}
  </style>
</head>
<body>
  <header>
    <h1>Origin App #{app_id}</h1>
    <span class="badge" id="ticker">tick: 0</span>
  </header>
  <canvas id="hero" width="800" height="400"></canvas>
  <div class="grid" id="feed"></div>
  <script>
    (function() {{
      const appId = {app_id};
      // 1. Paint procedural Canvas 2D buffer (triggers Skia/GPU raster allocation)
      const canvas = document.getElementById("hero");
      const ctx = canvas.getContext("2d");
      const grad = ctx.createLinearGradient(0, 0, 800, 400);
      grad.addColorStop(0, `hsl(${{(appId * 37) % 360}}, 70%, 35%)`);
      grad.addColorStop(1, `hsl(${{(appId * 37 + 120) % 360}}, 75%, 22%)`);
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, 800, 400);
      for (let i = 0; i < 180; i++) {{
        ctx.fillStyle = `hsla(${{(appId * 19 + i * 7) % 360}}, 80%, 60%, 0.35)`;
        ctx.beginPath();
        ctx.arc((i * 53 + appId * 17) % 800, (i * 29 + appId * 31) % 400, 12 + (i % 24), 0, Math.PI * 2);
        ctx.fill();
      }}

      // 2. Build realistic DOM tree (~900 nodes with inline SVGs)
      const feed = document.getElementById("feed");
      const frag = document.createDocumentFragment();
      for (let i = 0; i < 300; i++) {{
        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML =
          `<svg width="18" height="18" viewBox="0 0 18 18"><circle cx="9" cy="9" r="8" fill="hsl(${{(i * 11 + appId * 23) % 360}},65%,50%)"/></svg>` +
          `<div><strong>Item #${{appId}}-${{i}}</strong><div>Metric: ${{(i * 13.7 + appId).toFixed(1)}} ms</div></div>`;
        frag.appendChild(card);
      }}
      feed.appendChild(frag);

      // 3. Allocate realistic SPA client state (~5-6 MB JS heap)
      const records = [];
      const chunk = "fastchrome-benchmark-payload-".repeat(8);
      for (let i = 0; i < 6500; i++) {{
        records.push({{
          id: `${{appId}}-${{i}}`,
          title: `Workspace Event ${{i}} on Origin ${{appId}}`,
          body: chunk + i,
          tags: ["perf", "memory", `origin-${{appId}}`, `bucket-${{i % 16}}`],
          metrics: new Float64Array([i, appId, i * 1.15, Math.sin(i)]),
        }});
      }}
      const backingBuf = new Uint8Array(2 * 1024 * 1024);
      for (let i = 0; i < backingBuf.length; i += 4096) {{
        backingBuf[i] = (appId + i) & 0xff;
      }}
      window.__APP_STORE__ = {{ appId, records, backingBuf }};

      // 4. Live SPA background ticker (keeps renderer active in stock browsers)
      let ticks = 0;
      const ticker = document.getElementById("ticker");
      setInterval(() => {{
        ticks += 1;
        ticker.textContent = "tick: " + ticks;
        records[ticks % records.length].lastSeen = Date.now();
      }}, 1000);

      window.__FASTCHROME_APP_READY = true;
    }})();
  </script>
</body>
</html>
"""


SPEED_BENCH_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>FastChrome Foreground Speed Benchmark</title>
</head>
<body>
  <canvas id="c" width="1024" height="512"></canvas>
  <div id="mount"></div>
  <script>
    function runSpeedBench() {
      // 1. DOM creation, layout measurement, mutation & sort
      const tDom0 = performance.now();
      const mount = document.getElementById("mount");
      const items = [];
      for (let i = 0; i < 2500; i++) {
        const el = document.createElement("div");
        el.textContent = "Row " + ((i * 7919) % 2500);
        el.style.padding = "2px 4px";
        el.style.display = "inline-block";
        mount.appendChild(el);
        items.push(el);
      }
      let layoutSum = mount.offsetHeight;
      items.sort((a, b) => a.textContent.localeCompare(b.textContent));
      const frag = document.createDocumentFragment();
      for (const el of items) frag.appendChild(el);
      mount.appendChild(frag);
      layoutSum += mount.offsetHeight;
      const domMs = performance.now() - tDom0;

      // 2. JS Compute (prime sieve + JSON serialization/parse + array transforms)
      const tJs0 = performance.now();
      const limit = 350000;
      const sieve = new Uint8Array(limit);
      let primes = 0;
      for (let i = 2; i < limit; i++) {
        if (!sieve[i]) {
          primes++;
          for (let j = i * 2; j < limit; j += i) sieve[j] = 1;
        }
      }
      const dataset = Array.from({ length: 1800 }, (_, idx) => ({
        id: idx,
        name: "Record-" + idx,
        score: (idx * 31.4159) % 1000,
        nested: { active: idx % 2 === 0, tags: ["a", "b", "c" + (idx % 10)] },
      }));
      let checksum = primes + layoutSum;
      for (let r = 0; r < 25; r++) {
        const parsed = JSON.parse(JSON.stringify(dataset));
        checksum += parsed[r].id;
      }
      const jsMs = performance.now() - tJs0;

      // 3. Canvas 2D vector & fill throughput
      const tCan0 = performance.now();
      const ctx = document.getElementById("c").getContext("2d");
      for (let i = 0; i < 3500; i++) {
        ctx.fillStyle = `hsl(${i % 360}, 70%, 50%)`;
        ctx.fillRect((i * 17) % 980, (i * 13) % 480, 36, 24);
        ctx.strokeStyle = "rgba(255,255,255,0.2)";
        ctx.strokeRect((i * 17) % 980, (i * 13) % 480, 36, 24);
      }
      const canvasMs = performance.now() - tCan0;

      const totalMs = domMs + jsMs + canvasMs;
      // Normalized score: higher is faster (10000 / totalMs * 10)
      const score = Math.round((100000 / Math.max(1, totalMs)) * 10) / 10;
      return {
        domMs: Math.round(domMs * 10) / 10,
        jsMs: Math.round(jsMs * 10) / 10,
        canvasMs: Math.round(canvasMs * 10) / 10,
        totalMs: Math.round(totalMs * 10) / 10,
        score,
        checksum,
      };
    }
    window.__SPEED_RESULT__ = runSpeedBench();
  </script>
</body>
</html>
"""


class QuietHTTPServer(http.server.ThreadingHTTPServer):
    """Python's own version looks up its host name on the network, and macOS asks the user about that."""

    daemon_threads = True
    request_queue_size = 128  # browsers open six connections at once

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]

    def handle_error(self, request: object, client_address: object) -> None:
        return  # browsers drop connections all the time


class _ThreadingHTTPServer(QuietHTTPServer):
    allow_reuse_address = True


class _WorkloadHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/speed-bench"):
            body = SPEED_BENCH_HTML.encode("utf-8")
        elif self.path.startswith("/app/"):
            tail = self.path.split("/app/", 1)[1].split("?", 1)[0]
            try:
                app_id = int(tail)
            except ValueError:
                app_id = 1
            body = APP_PAGE_HTML.format(app_id=app_id).encode("utf-8")
        else:
            body = b"<!DOCTYPE html><html><body>FastChrome Workload Server OK</body></html>"

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # Not no-store: that would also bar pages from the back/forward cache and skew that comparison.
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)


class WorkloadServer:
    """Context-managed local HTTP server serving multi-origin benchmark apps."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._server = _ThreadingHTTPServer((host, port), _WorkloadHandler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def url_for_tab(self, idx: int) -> str:
        return f"http://app-{idx:02d}.localhost:{self.port}/app/{idx}"

    def speed_bench_url(self) -> str:
        return f"http://speed.localhost:{self.port}/speed-bench"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "WorkloadServer":
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.stop()
