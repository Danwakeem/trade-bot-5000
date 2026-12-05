"""`python -m tradebot.dashboard`. Run through scripts/dashboard."""

import argparse
import os
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path

from tradebot import provisional, redact
from tradebot.dashboard.server import App, Server
from tradebot.dashboard.summary import Summaries

PASSWORD_ENV = "DASHBOARD_PASSWORD"
MIN_PASSWORD = 8
NICE = 10
PORT = 8787
REPO = Path(__file__).parents[3]


def report(line: str) -> None:
    print(f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} {line}", file=sys.stderr, flush=True)


def take_password(environ) -> str:
    """The password, after removing it and every key from the environment: the dashboard
    needs none of the keys that scripts/with-keys loads."""
    password = environ.get(PASSWORD_ENV, "")
    redact.register(*(environ.get(name, "") for name in redact.SECRET_ENV))
    for name in redact.SECRET_ENV:
        environ.pop(name, None)
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dashboard", description=__doc__, allow_abbrev=False)
    data = Path(os.environ.get("TRADEBOT_DATA") or REPO / "data")
    parser.add_argument("--data", type=Path, default=data, help="data directory, read only")
    parser.add_argument("--dist", type=Path, default=REPO / "web" / "dist")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument(
        "--provisional",
        type=Path,
        default=provisional.default_path(),
        help="the founder's provisional file (D-0031)",
    )
    args = parser.parse_args(argv)
    with redact.guard():
        password = take_password(os.environ)
        if len(password) < MIN_PASSWORD:
            report(f"refused: {PASSWORD_ENV} is missing or shorter than {MIN_PASSWORD}")
            return 2
        if not (args.dist / "index.html").is_file():
            report("refused: the frontend is not built; run scripts/dashboard build")
            return 2
        os.nice(NICE)  # never compete with the recorder
        summaries = Summaries(args.data.expanduser() / "shadow", report=report)
        app = App(
            password,
            summaries,
            args.dist,
            report=report,
            provisional_file=args.provisional,
        )
        try:
            server = Server(app, args.port)
        except OSError:
            report(f"refused: cannot listen on port {args.port}")
            return 1

        def stop(*_):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop)
        report(f"listening on 127.0.0.1:{args.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            report("stopped")
        finally:
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
