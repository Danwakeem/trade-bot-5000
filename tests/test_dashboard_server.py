"""Login, rate limit, cookie flags and deny-by-default, over real loopback HTTP."""

import http.client
import json
import socket
import threading
import urllib.parse

import duckdb
import pytest
from dashboard_helpers import MODEL, NOW, call, make_shadow

from tradebot import provisional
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
        provisional_file=tmp_path / "config" / "provisional.json",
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
    request.shadow = shadow
    yield request
    server.shutdown()
    server.server_close()


def cookie_of(response) -> str:
    return response.headers["Set-Cookie"].split(";")[0]


PROTECTED = [
    "/", "/index.html", "/assets/app.js", "/api/summary", "/api/events", "/api/anything",
    "/api/provisional",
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


def test_wrong_passwords_back_off_exponentially_and_never_for_long(served):
    delays = []
    for _ in range(9):
        status, response, _ = served.login("wrong-password")
        assert status == 401 and "Set-Cookie" not in response.headers
        # Waiting: even the right password is refused, and nothing is compared.
        served.app.password_matches = lambda given: pytest.fail("compared while waiting")
        status, response, _ = served.login()
        assert status == 429 and "Set-Cookie" not in response.headers
        delays.append(int(response.headers["Retry-After"]))
        del served.app.password_matches
        served.clock.now += delays[-1]
    assert delays == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    assert served.login()[0] == 303  # the founder is at most 60 s away
    assert served.login("wrong-password")[0] == 401
    assert served.login()[1].headers["Retry-After"] == "1"  # success reset it
    assert "wrong-password" not in " ".join(served.said)


FOUNDER_ROW = {
    "strategy": "decision", "model": MODEL, "variant": "news", "trades": 1,
    "gross_bps": 4321.5, "spread_bps": 0.5, "fees_bps": 0.25, "model_bps": 0.125,
    "net_bps": 4320.625,
}  # fmt: skip


def test_the_provisional_page_is_behind_the_login_and_its_own_route(served, capfd):
    file = served.app.provisional_file
    status, _, data = served("GET", "/api/provisional")
    assert status == 401 and b"rows" not in data
    cookie = cookie_of(served.login()[1])
    assert served("GET", "/api/provisional", cookie=cookie)[2] == b"null"  # no file yet
    file.parent.mkdir(parents=True)
    file.write_bytes(provisional.encode({"rows": [FOUNDER_ROW]}))
    file.chmod(0o600)
    status, response, data = served("GET", "/api/provisional", cookie=cookie)
    assert status == 200 and json.loads(data) == {"rows": [FOUNDER_ROW]}
    assert response.headers["Cache-Control"] == "no-store"
    # Signed out, nothing; and no value in any other payload or anything said.
    assert b"4321" not in served("GET", "/api/provisional")[2]
    for path in ("/api/summary", "/api/events"):
        assert b"4321" not in served("GET", path, cookie=cookie)[2]
    captured = capfd.readouterr()
    assert "4321" not in " ".join(served.said) + captured.out + captured.err
    assert served("POST", "/api/provisional", cookie=cookie)[0] == 405


@pytest.mark.parametrize(
    "document",
    [{"rows": [FOUNDER_ROW], "p_value": 0.04}, {"rows": [FOUNDER_ROW | {"pnl": 4321.0}]}],
)
def test_a_provisional_file_with_any_extra_field_serves_nothing(served, document):
    served.app.provisional_file.parent.mkdir(parents=True)
    served.app.provisional_file.write_text(json.dumps(document))
    served.app.provisional_file.chmod(0o600)
    cookie = cookie_of(served.login()[1])
    assert served("GET", "/api/provisional", cookie=cookie)[2] == b"null"
    assert "4321" not in " ".join(served.said)


def test_refused_attempts_do_not_extend_the_wait():
    clock = Clock()
    limiter = web.LoginLimiter(clock=clock)
    assert limiter.reserve("a") == 0
    for _ in range(100):
        assert limiter.reserve("a") == 1
    clock.now += 1
    assert limiter.reserve("a") == 0 and limiter.reserve("a") == 2


def test_the_backoff_is_per_address():
    limiter = web.LoginLimiter(clock=Clock())
    assert limiter.reserve("192.0.2.1") == 0 and limiter.reserve("192.0.2.1") == 1
    assert limiter.reserve("192.0.2.2") == 0


def test_the_backoff_holds_for_simultaneous_attempts(served):
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(served.login("wrong-password")[0]))
        for _ in range(20)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [401] + [429] * 19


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
    assert json.loads(events[0]) == json.loads(served("GET", "/api/summary", cookie=cookie)[2])
    assert b": still here" in data


def both_payloads(served, cookie):
    summary = served("GET", "/api/summary", cookie=cookie)
    stream = served("GET", "/api/events", cookie=cookie)
    assert summary[0] == stream[0] == 200
    event = next(x[6:] for x in stream[2].splitlines() if x.startswith(b"data: "))
    return summary[2], event


def test_a_result_dressed_as_a_served_identity_reaches_neither_endpoint(served):
    """The reviewer's case: name-shaped text on an identity-mismatch call."""
    with duckdb.connect(str(served.shadow / "decisions.duckdb")) as db:
        call(db, 70, reason="identity_mismatch", served="Synthetic return plus twelve")
        call(db, 71, provider="Sharpe two point one", model=MODEL)
    for data in both_payloads(served, cookie_of(served.login()[1])):
        assert b"Synthetic" not in data and b"Sharpe" not in data
        rows = json.loads(data)["models"][0]["served"]
        assert {"served_model": "mismatch", "provider": "mismatch", "calls": 2} in rows


def test_both_endpoints_drop_and_count_what_the_builder_should_not_have_made(served):
    cookie = cookie_of(served.login()[1])
    made = served.app.summaries.get()
    served.app.summaries.get = lambda: made | {"pnl": 43219.5, "spend": {"total_usd": -43219.5}}
    for data in both_payloads(served, cookie):
        assert b"43219" not in data and b"pnl" not in data
        sent = json.loads(data)
        assert sent["spend"] == {"total_usd": None, "today_usd": None} and sent["dropped"] == 3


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
