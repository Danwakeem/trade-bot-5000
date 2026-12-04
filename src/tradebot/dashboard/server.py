"""The HTTP server: login, one JSON summary, its SSE stream and the built frontend.

Every request needs a session except `GET /login` and `POST /login`. It listens on
127.0.0.1 only; TLS ends in the OpenTunnel service on this machine (D-0012). All visitors
therefore arrive from the same address, so the login limit is global.
"""

import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tradebot.dashboard.summary import Summaries

COOKIE = "__Host-session"  # the browser requires Secure, Path=/ and no Domain
SESSION_S = 7 * 24 * 3600
MAX_SESSIONS = 20
MAX_FAILURES = 5
FAILURE_WINDOW_S = 15 * 60
MAX_BODY = 4096
MAX_CONNECTIONS = 32
MAX_STREAMS = 6
STREAM_EVERY_S = 15.0
STREAM_LIFE_S = 30 * 60.0
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'; object-src 'none'"
    ),
    "Referrer-Policy": "same-origin",  # never send the tunnel URL elsewhere
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
}

LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in</title>
<style>
body{{font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;
margin:0;background:#0a0a0a;color:#fafafa}}
form{{display:grid;gap:12px;width:min(320px,90vw)}}
input,button{{font:inherit;padding:10px;border-radius:8px;border:1px solid #404040}}
input{{background:#171717;color:inherit}}button{{background:#fafafa;color:#171717}}
p{{color:#f87171;margin:0}}
</style></head><body>
<form method="post" action="/login">
<h1>Study dashboard</h1>
{message}
<input type="password" name="password" autocomplete="current-password" required
 aria-label="Password" placeholder="Password">
<button type="submit">Sign in</button>
</form></body></html>
"""


class LoginLimiter:
    """At most `limit` attempts that are not successes in any `window_s`. While locked,
    nothing is compared, so a locked-out guesser learns nothing."""

    def __init__(self, limit=MAX_FAILURES, window_s=FAILURE_WINDOW_S, clock=time.monotonic):
        self.limit, self.window_s, self._clock = limit, window_s, clock
        self._attempts: deque[float] = deque()
        self._lock = threading.Lock()

    def reserve(self) -> int:
        """0 and the attempt is counted; otherwise the seconds to wait."""
        with self._lock:
            now = self._clock()
            while self._attempts and now - self._attempts[0] >= self.window_s:
                self._attempts.popleft()
            if len(self._attempts) >= self.limit:
                return int(self.window_s - (now - self._attempts[0])) + 1
            self._attempts.append(now)
            return 0

    def succeeded(self) -> None:
        with self._lock:
            self._attempts.clear()


class Sessions:
    """Random tokens held in memory: a restart signs everyone out."""

    def __init__(self, life_s=SESSION_S, limit=MAX_SESSIONS, clock=time.monotonic):
        self.life_s, self.limit, self._clock = life_s, limit, clock
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            while len(self._expiry) >= self.limit:
                self._expiry.pop(next(iter(self._expiry)))
            self._expiry[self._key(token)] = self._clock() + self.life_s
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            expiry = self._expiry.get(self._key(token))
            return expiry is not None and self._clock() < expiry

    def end(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._expiry.pop(self._key(token), None)


class App:
    def __init__(
        self,
        password: str,
        summaries: Summaries,
        dist: Path,
        limiter: LoginLimiter | None = None,
        sessions: Sessions | None = None,
        stream_every_s: float = STREAM_EVERY_S,
        stream_life_s: float = STREAM_LIFE_S,
        report: Callable[[str], None] = lambda line: None,
    ):
        if not password:
            raise ValueError("no password")
        self._digest = hashlib.sha256(password.encode()).digest()
        self.summaries, self.dist = summaries, Path(dist)
        self.limiter = limiter or LoginLimiter()
        self.sessions = sessions or Sessions()
        self.stream_every_s, self.stream_life_s = stream_every_s, stream_life_s
        self.streams = threading.BoundedSemaphore(MAX_STREAMS)
        self.stopping = threading.Event()
        self.report = report

    def password_matches(self, given: str) -> bool:
        digest = hashlib.sha256(given.encode("utf-8", "replace")).digest()
        return hmac.compare_digest(digest, self._digest)  # constant time


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "dashboard", ""
    timeout = 30  # a slow or silent client cannot hold a thread

    @property
    def app(self) -> App:
        return self.server.app

    def log_message(self, format, *args) -> None:
        pass  # request lines and headers carry the tunnel hostname

    def _send(self, status: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8",
              headers: dict[str, str] | None = None) -> None:  # fmt: skip
        self.send_response(status)
        for name, value in (SECURITY_HEADERS | (headers or {})).items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None) -> None:
        """The library's own errors (bad request line, unknown method): no echo."""
        self.close_connection = True
        self._send(code, b"error\n")

    def _redirect(self, to: str, headers: dict[str, str] | None = None) -> None:
        self._send(303, headers={"Location": to} | (headers or {}))

    def _token(self) -> str | None:
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return None
        return morsel.value if morsel else None

    def _login_page(self, status: int, message: str = "", headers=None) -> None:
        note = f'<p role="alert">{message}</p>' if message else ""
        page = LOGIN_PAGE.format(message=note).encode()
        self._send(status, page, TYPES[".html"], headers)

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")

    def _route(self) -> None:
        """Deny by default: only the login routes are reachable without a session."""
        path = urllib.parse.urlsplit(self.path).path
        method = "GET" if self.command == "HEAD" else self.command
        if path == "/login" and method == "GET":
            return self._login_page(200)
        if path == "/login" and method == "POST":
            return self._login()
        if not self.app.sessions.valid(self._token()):
            if method == "GET" and not path.startswith("/api/"):
                return self._redirect("/login")
            return self._send(401, b"sign in\n")
        if path == "/logout" and method == "POST":
            return self._logout()
        if method != "GET":
            return self._send(405, b"read only\n")
        if path == "/api/summary":
            return self._summary()
        if path == "/api/events":
            return self._events()
        return self._static(path)

    def _guarded(self) -> None:
        try:
            self._route()
        except (BrokenPipeError, ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as error:  # a refused allow-list lands here: nothing was sent
            self.app.report(f"request failed: {type(error).__name__}")
            self.close_connection = True
            self._send(500, b"error\n")

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _guarded

    def _login(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._send(411, b"length required\n")
        if not 0 <= length <= MAX_BODY:
            return self._send(413, b"too large\n")
        body = self.rfile.read(length).decode("utf-8", "replace")
        if not self._same_origin():
            return self._send(403, b"cross-origin\n")
        wait = self.app.limiter.reserve()
        if wait:
            self.app.report("login refused: too many attempts")
            return self._login_page(
                429, "Too many attempts. Try again later.", {"Retry-After": str(wait)}
            )
        given = urllib.parse.parse_qs(body).get("password", [""])[0]
        if not self.app.password_matches(given):
            self.app.report("login failed")
            return self._login_page(401, "Wrong password.")
        self.app.limiter.succeeded()
        token = self.app.sessions.create()
        cookie = (
            f"{COOKIE}={token}; Path=/; Max-Age={self.app.sessions.life_s}; "
            "HttpOnly; Secure; SameSite=Strict"
        )
        self._redirect("/", {"Set-Cookie": cookie})

    def _logout(self) -> None:
        if not self._same_origin():
            return self._send(403, b"cross-origin\n")
        self.app.sessions.end(self._token())
        cookie = f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict"
        self._redirect("/login", {"Set-Cookie": cookie})

    def _json(self) -> bytes:
        return json.dumps(self.app.summaries.get(), allow_nan=False).encode()

    def _summary(self) -> None:
        self._send(200, self._json(), "application/json")

    def _events(self) -> None:
        """Server-sent events: the summary whenever it changes, a comment otherwise."""
        if self.command == "HEAD":
            return self._send(200, kind="text/event-stream")
        if not self.app.streams.acquire(blocking=False):
            return self._send(503, b"too many streams\n")
        try:
            token = self._token()
            self.send_response(200)
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            sent, ends = None, time.monotonic() + self.app.stream_life_s
            while time.monotonic() < ends and self.app.sessions.valid(token):
                try:
                    data = self._json()
                except Exception as error:
                    self.app.report(f"stream failed: {type(error).__name__}")
                    return
                self.wfile.write(b": still here\n\n" if data == sent else
                                 b"data: " + data + b"\n\n")  # fmt: skip
                self.wfile.flush()
                sent = data
                if self.app.stopping.wait(self.app.stream_every_s):
                    return
        finally:
            self.app.streams.release()

    def _static(self, path: str) -> None:
        """A file of the built frontend. Only the listed types, only inside `dist`."""
        relative = "index.html" if path == "/" else path.lstrip("/")
        root = self.app.dist.resolve()
        try:
            file = (root / relative).resolve()
            kind = TYPES.get(file.suffix)
            if kind is None or not file.is_relative_to(root) or not file.is_file():
                return self._send(404, b"not found\n")
        except (OSError, ValueError):
            return self._send(404, b"not found\n")
        self._send(200, file.read_bytes(), kind)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = MAX_CONNECTIONS

    def __init__(self, app: App, port: int, host: str = "127.0.0.1"):
        self.app = app
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__((host, port), Handler)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)  # over the limit: drop, do not queue threads
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address) -> None:
        self.app.report("connection error")

    def server_close(self) -> None:
        self.app.stopping.set()
        super().server_close()
