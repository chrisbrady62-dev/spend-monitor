"""Browser-based Plaid Link flow for production institutions.

Spins up a localhost-only HTTP server, opens the user's default browser
to a page that runs Plaid Link, captures the public_token via the JS
onSuccess callback, and returns it to the caller. Stdlib only.

Used by setup_link.py when PLAID_ENV=production. Localhost (127.0.0.1)
is on Plaid's default Link allowlist.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

log = logging.getLogger("link_browser")

DEFAULT_PORT = 5174
DEFAULT_TIMEOUT_S = 300

_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>spend-monitor: link account</title>
  <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
           padding: 60px 40px; max-width: 600px; margin: 0 auto; color: #1a1a1a; }
    h1 { font-size: 22px; margin-top: 0; }
    p { line-height: 1.6; color: #444; }
    button { padding: 12px 28px; font-size: 15px; font-weight: 600;
             background: #1a1a1a; color: white; border: 0; border-radius: 6px;
             cursor: pointer; }
    button:hover { background: #333; }
    button:disabled { background: #999; cursor: default; }
    #status { margin-top: 24px; padding: 12px; border-radius: 6px;
              font-size: 14px; min-height: 20px; }
    .status-info { background: #f0f4f8; color: #444; }
    .status-success { background: #e6f5e9; color: #1f6f3f; }
    .status-error { background: #fdecec; color: #b94040; }
  </style>
</head>
<body>
  <h1>spend-monitor: link account</h1>
  <p>Click the button below to open Plaid Link and log into the institution
     you want to connect (e.g., American Express). When the flow completes,
     the access token is sent back to spend-monitor and you can close this tab.</p>
  <button id="link-btn">Open Plaid Link</button>
  <div id="status" class="status-info">Ready.</div>
  <script>
    const status = document.getElementById('status');
    const btn = document.getElementById('link-btn');

    function setStatus(text, kind) {
      status.textContent = text;
      status.className = 'status-' + (kind || 'info');
    }

    async function postBack(payload) {
      try {
        await fetch('/callback', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload),
        });
      } catch (e) {
        // server may already have shut down after success - that's fine.
      }
    }

    const handler = Plaid.create({
      token: '__LINK_TOKEN__',
      onSuccess: async (public_token, metadata) => {
        btn.disabled = true;
        setStatus('Linked. Sending token to spend-monitor...', 'success');
        await postBack({public_token: public_token, metadata: metadata});
        setStatus('Done. You can close this tab.', 'success');
      },
      onExit: async (err, metadata) => {
        if (err) {
          const msg = err.error_message || err.error_code || 'Unknown error';
          setStatus('Error: ' + msg, 'error');
          await postBack({error: msg});
        } else {
          setStatus('Cancelled. Click the button to retry.', 'info');
        }
      },
    });
    btn.onclick = () => { setStatus('Opening Plaid Link...', 'info'); handler.open(); };
  </script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    captured: dict = {}
    link_token: str = ""

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = _HTML.replace("__LINK_TOKEN__", self.link_token).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/callback":
            length = int(self.headers.get("Content-Length", "0"))
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                data = {}
            self.captured.update(data)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


def link_via_browser(
    link_token: str,
    *,
    port: int = DEFAULT_PORT,
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> tuple[str, dict]:
    """Block until the user completes Plaid Link in the browser. Returns
    (public_token, metadata). Raises on timeout, error, or cancellation."""
    _Handler.captured = {}
    _Handler.link_token = link_token

    server = HTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    url = f"http://127.0.0.1:{port}/"
    log.info("Opening browser to %s ...", url)
    log.info("If the browser doesn't open automatically, paste that URL into a browser yourself.")
    webbrowser.open(url)
    log.info("Waiting up to %ds for you to complete Plaid Link...", timeout_s)

    deadline = time.time() + timeout_s
    try:
        while time.time() < deadline:
            if _Handler.captured.get("public_token"):
                return _Handler.captured["public_token"], _Handler.captured.get("metadata", {})
            if _Handler.captured.get("error"):
                raise RuntimeError(f"Plaid Link reported an error: {_Handler.captured['error']}")
            time.sleep(0.5)
        raise RuntimeError("Timed out waiting for Plaid Link.")
    finally:
        server.shutdown()
        server.server_close()
