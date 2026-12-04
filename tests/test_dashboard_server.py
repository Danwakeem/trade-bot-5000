"""Login, rate limit, cookie flags and deny-by-default, over real loopback HTTP."""

import http.client
import json
import socket
import threading
import urllib.parse

import pytest
from dashboard_helpers import NOW, make_shadow

from tradebot.dashboard import server as web
from tradebot.dashboard.__main__ import take_password
from tradebot.dashboard.summary import Summaries

PASSWORD = "dummy-password-1"
_CONNECT = socket.socket.connect  # saved before conftest refuses every connection


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch, no_network_and_no_keys):
    def connect(sock, address):
        assert address[0] == "127.0.0.1", "only loopback"
        return _CONNECT(sock, address)

    def resolve(host, port, *args, **kwargs):
        assert host == "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port))]

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "getfqdn", lambda name="": "localhost")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def served(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.js").write_text("outside")
    shadow = make_shadow(tmp_path)
    clock, said = Clock(), []
    app = web.App(
        PASSWORD,
        Summaries(shadow, now=lambda: NOW),
        dist,
        limiter=web.LoginLimiter(clock=clock),
        sessions=web.Sessions(clock=clock),
        stream_every_s=0.05,
        stream_life_s=0.2,
        report=said.append,
    )
    server = web.Server(app, 0)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()

    def request(method, path, body=None, headers=None, cookie=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        headers = dict(headers or {})
        if cookie:
            headers["Cookie"] = cookie
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, response, data

    def login(password=PASSWORD, headers=None):
        form = urllib.parse.urlencode({"password": password})
        kind = {"Content-Type": "application/x-www-form-urlencoded"}
        return request("POST", "/login", form, kind | (headers or {}))

    request.login, request.app, request.clock, request.said = login, app, clock, said
    yield request
    server.shutdown()
    server.server_close()


def cookie_of(response) -> str:
    return response.headers["Set-Cookie"].split(";")[0]


PROTECTED = [
    "/", "/index.html", "/assets/app.js", "/api/summary", "/api/events", "/api/anything",
    "/favicon.ico", "/login/", "/Login", "/api/summary?x=1", "/../secret.js",
]  # fmt: skip


@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"])
def test_every_route_needs_a_session(served, method, path):
    if method == "POST" and path.split("?")[0] == "/login":
        pytest.skip("the login itself")
    for cookie in (None, f"{web.COOKIE}=forged"):
        status, response, data = served(method, path, cookie=cookie)
        assert status in (303, 401), (status, path)
        if status == 303:
            assert response.headers["Location"] == "/login"
        assert b"models" not in data and b"app" not in data and b"console" not in data


def test_unknown_methods_are_refused_without_a_session(served):
    status, _, data = served("TRACE", "/api/summary")
    assert status == 501 and b"models" not in data


def test_the_login_page_is_public_and_holds_no_data(served):
    status, response, data = served("GET", "/login")
    assert status == 200 and b'type="password"' in data
    assert PASSWORD.encode() not in data and b"<script" not in data
    assert "Set-Cookie" not in response.headers


def test_a_login_sets_a_locked_down_cookie_and_opens_the_routes(served):
    status, response, data = served.login()
    assert status == 303 and response.headers["Location"] == "/"
    attributes = [a.strip() for a in response.headers["Set-Cookie"].split(";")]
    assert attributes[0].startswith("__Host-session=") and len(attributes[0]) > 40
    assert {"HttpOnly", "Secure", "SameSite=Strict", "Path=/"} <= set(attributes)
    assert not [a for a in attributes if a.startswith("Domain")]
    cookie = cookie_of(response)
    status, response, data = served("GET", "/api/summary", cookie=cookie)
    assert status == 200 and json.loads(data)["models"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert PASSWORD.encode() not in data
    assert served("GET", "/", cookie=cookie)[2] == b"<html>app</html>"
    assert served("GET", "/assets/app.js", cookie=cookie)[0] == 200


def test_signed_in_requests_are_still_read_only_and_stay_inside_dist(served):
    cookie = cookie_of(served.login()[1])
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert served(method, "/api/summary", cookie=cookie)[0] == 405
    for path in ("/../secret.js", "/assets/../../secret.js", "/%2e%2e/secret.js",
                 "//etc/passwd", "/assets", "/nothing.js"):  # fmt: skip
        status, _, data = served("GET", path, cookie=cookie)
        assert status == 404 and b"outside" not in data, path


def test_wrong_passwords_are_refused_and_then_rate_limited(served):
    for _ in range(web.MAX_FAILURES):
        status, response, _ = served.login("wrong-password")
        assert status == 401 and "Set-Cookie" not in response.headers
    # Locked: even the right password is refused, and nothing is compared.
    served.app.password_matches = lambda given: pytest.fail("compared while locked")
    status, response, _ = served.login()
    assert status == 429 and int(response.headers["Retry-After"]) > 0
    assert "Set-Cookie" not in response.headers
    del served.app.password_matches
    served.clock.now += web.FAILURE_WINDOW_S
    assert served.login()[0] == 303
    assert "wrong-password" not in " ".join(served.said)


def test_the_limit_holds_for_simultaneous_attempts(served):
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(served.login("wrong-password")[0]))
        for _ in range(20)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results).count(401) == web.MAX_FAILURES
    assert sorted(results).count(429) == 20 - web.MAX_FAILURES


def test_cross_origin_and_oversized_logins_are_refused(served):
    assert served.login(headers={"Origin": "https://elsewhere.example"})[0] == 403
    assert served("POST", "/login", "password=" + "x" * 10_000)[0] == 413


def test_logout_and_expiry_end_the_session(served):
    cookie = cookie_of(served.login()[1])
    status, response, _ = served("POST", "/logout", cookie=cookie)
    assert status == 303 and "Max-Age=0" in response.headers["Set-Cookie"]
    assert served("GET", "/api/summary", cookie=cookie)[0] == 401
    cookie = cookie_of(served.login()[1])
    served.clock.now += web.SESSION_S
    assert served("GET", "/api/summary", cookie=cookie)[0] == 401


def test_the_stream_sends_the_same_allowed_summary_then_ends(served):
    cookie = cookie_of(served.login()[1])
    status, response, data = served("GET", "/api/events", cookie=cookie)
    assert status == 200 and response.headers["Content-Type"] == "text/event-stream"
    events = [line[6:] for line in data.splitlines() if line.startswith(b"data: ")]
    assert len(events) == 1, "an unchanged summary is not sent again"
    assert json.loads(events[0]) == served.app.summaries.get()
    assert b": still here" in data


def test_a_summary_that_breaks_the_list_sends_nothing(served):
    cookie = cookie_of(served.login()[1])

    def broken():
        from tradebot.dashboard import allow

        return allow.enforce({"pnl": 12.5})

    served.app.summaries.get = broken
    status, _, data = served("GET", "/api/summary", cookie=cookie)
    assert status == 500 and data == b"error\n"
    status, _, data = served("GET", "/api/events", cookie=cookie)
    assert b"12.5" not in data and b"pnl" not in data


def test_no_keys_or_password_stay_in_the_environment():
    environ = {
        "DASHBOARD_PASSWORD": PASSWORD,
        "APCA_API_KEY_ID": "PKFAKEFAKEFAKE",
        "APCA_API_SECRET_KEY": "fake-secret-value",
        "OPENROUTER_API_KEY": "sk-or-fake-value",
        "PATH": "/bin",
    }
    assert take_password(environ) == PASSWORD
    assert environ == {"PATH": "/bin"}
