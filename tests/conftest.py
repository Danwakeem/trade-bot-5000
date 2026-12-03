import socket

import pytest


class NetworkUsed(BaseException):
    """BaseException, so fail-closed `except Exception` code cannot swallow it."""


@pytest.fixture(autouse=True)
def no_network_and_no_keys(monkeypatch):
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise NetworkUsed("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    for name in ("OPENROUTER_API_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    yield
    assert not attempts, "a test tried to use the network"
