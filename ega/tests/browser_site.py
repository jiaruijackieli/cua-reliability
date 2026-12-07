"""A tiny local site, registered as BrowserGym tasks, for testing the browser adapter
without the benchmarks' infrastructure.

Importing this module registers "browsergym/egatest.network" and
"browsergym/egatest.unknown". Tests add matching `Family` entries to
`benchmarks.FAMILIES`, so the two tasks stand in for a WebArena-like benchmark
(server-side state, graded answer) and a WorkArena/MiniWoB-like one.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import playwright.sync_api
from browsergym.core.registration import register_task
from browsergym.core.task import AbstractBrowserTask

ANSWER = "42"

HOME = """<!doctype html><html><head><title>Home</title></head><body>
<a href="/about">About</a>
<form method="get" action="/search"><input name="q" aria-label="Query"><button>Search</button></form>
<form id="save" method="post" action="/save"><button>Save</button></form>
<a href="#" onmouseover="fetch('/ping', {method: 'POST'})">ping on hover</a>
<a href="#" onmouseover="document.getElementById('save').submit()">submit on hover</a>
<button onclick="fetch('/graphql', {method: 'POST', body: JSON.stringify({query: 'query { x }'})})">Load</button>
<button onclick="fetch('/graphql', {method: 'POST', body: JSON.stringify({query: 'mutation { y }'})})">Change</button>
<p>Saved: {saved}</p>
</body></html>"""


class Site:
    def __init__(self) -> None:
        self.saved = 0
        self.requests: list[tuple[str, str]] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, body: str = "", location: str | None = None) -> None:
                data = body.encode()
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                parts = urlsplit(self.path)
                site.requests.append(("GET", parts.path))
                if parts.path == "/":
                    self._send(200, HOME.replace("{saved}", str(site.saved)))
                elif parts.path == "/about":
                    self._send(200, "<title>About</title><p>The answer is 42.</p>")
                elif parts.path == "/search":
                    q = parse_qs(parts.query).get("q", [""])[0]
                    self._send(200, f"<title>Search</title><p>Results for {q}</p>")
                else:
                    self._send(404, "not found")

            def do_POST(self) -> None:  # noqa: N802
                path = urlsplit(self.path).path
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                site.requests.append(("POST", path))
                if path == "/save":
                    site.saved += 1
                    self._send(303, location="/")
                else:
                    self._send(200, json.dumps({"ok": True}))

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def posts(self, path: str) -> int:
        return self.requests.count(("POST", path))


class SiteTask(AbstractBrowserTask):
    """Graded like WebArena: a chat message is the final answer, and ends the episode."""

    def __init__(self, seed: int | None) -> None:
        super().__init__(seed)
        self.slow_mo = 0
        self.timeout = 5000
        self.site: Site | None = None

    @classmethod
    def get_task_id(cls) -> str:
        return "egatest"

    def setup(self, page: playwright.sync_api.Page) -> tuple[str, dict]:
        self.site = Site()
        page.goto(self.site.url + "/")
        return "Find the answer on the About page.", {}

    def teardown(self) -> None:
        if self.site:
            self.site.stop()

    def validate(self, page: playwright.sync_api.Page, chat_messages: list[dict]) -> tuple[float, bool, str, dict]:
        if chat_messages and chat_messages[-1]["role"] == "assistant":
            return float(chat_messages[-1]["message"] == ANSWER), True, "", {}
        return 0.0, False, "", {}


for _name in ("egatest.network", "egatest.unknown"):
    register_task(_name, SiteTask)
