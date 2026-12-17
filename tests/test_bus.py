"""WebSocket fan-out: bounded, and immune to clients that stop reading."""

import base64
import gzip
import json
import os
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

import pytest
from websockets.sync.client import connect

from scout_sensor_demo_map import bus


def _ws_url(live_server_url: str, kind: str) -> str:
    return live_server_url.replace("http://", "ws://") + f"/ws/{kind}"


def _post(url: str, data: bytes) -> None:
    urllib.request.urlopen(urllib.request.Request(url, data=data, method="POST"), timeout=30).read()


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5):
            return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def _stalled_ws(live_server_url: str, kind: str) -> socket.socket:
    """A WebSocket handshake over a raw socket that then never reads."""
    url = urlparse(live_server_url)
    sock = socket.create_connection((url.hostname, url.port))
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(
        f"GET /ws/{kind} HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
    )
    assert b" 101 " in sock.recv(1024)
    return sock


def test_stalled_client_is_dropped_and_others_keep_receiving(
    live_server_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bus, "CLIENT_QUEUE_SIZE", 50)
    stalled = _stalled_ws(live_server_url, "heartbeat")
    with connect(_ws_url(live_server_url, "heartbeat")) as healthy:
        time.sleep(0.2)  # both registered
        connected = bus.client_count()
        # ~15 MB of heartbeats (well beyond any socket buffer) in one gzip POST
        flood = [{"flood": i, "pad": "x" * 10_000} for i in range(1_500)]
        _post(f"{live_server_url}/heartbeat", gzip.compress(json.dumps(flood).encode()))
        _post(f"{live_server_url}/heartbeat", json.dumps({"marker": True}).encode())

        # the healthy client gets everything up to the marker - not stalled
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if json.loads(healthy.recv(timeout=15)).get("marker"):
                break
        else:
            pytest.fail("healthy client never received the marker")

        # ... while the stalled one was disconnected by the server
        assert bus.client_count() == connected - 1
    stalled.close()


def test_unknown_websocket_type_is_rejected(live_server_url: str) -> None:
    assert _status(f"{live_server_url}/ws/whatever") == 404


def test_websocket_connections_are_limited(
    live_server_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bus, "MAX_CLIENTS", bus.client_count() + 1)
    with connect(_ws_url(live_server_url, "odid")):
        time.sleep(0.2)
        with pytest.raises(Exception, match="503"):
            connect(_ws_url(live_server_url, "odid"))
