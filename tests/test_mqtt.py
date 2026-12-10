"""MQTT ingestion must survive bad payloads and a broker that goes away."""

import asyncio
import gzip
import json
from types import SimpleNamespace
from typing import Any, AsyncIterator, Optional

import aiomqtt
import pytest

from scout_sensor_demo_map import ingest_mqtt
from scout_sensor_demo_map.payload import MAX_DECOMPRESSED_SIZE, PayloadError, split_messages

GOOD = {"sn": "MQTT1", "gnss_satellites": 7}

BAD_PAYLOADS = [
    b"\x1f\x8b corrupt gzip",
    b"\xff\xfe not utf-8",
    b"[" * 100_000,  # nesting deeper than Python's recursion limit
    b"9" * 5_000,  # int longer than Python's int/str conversion limit
    gzip.compress(b" " * (MAX_DECOMPRESSED_SIZE + 1)),
]


@pytest.mark.parametrize("body", ["[" * 100_000, "9" * 5_000])
def test_json_python_refuses_raises_payload_error(body: str) -> None:
    with pytest.raises(PayloadError):
        split_messages(body)


def _message(topic: str, payload: bytes) -> SimpleNamespace:
    return SimpleNamespace(topic=SimpleNamespace(value=topic), payload=payload)


class FakeClient:
    """aiomqtt.Client stand-in: connection 1 is refused, connection 2
    delivers `deliver` and then drops, connection 3 stays idle."""

    attempts = 0
    deliver: list[SimpleNamespace] = []

    def __init__(self, hostname: str, port: int) -> None:
        pass

    async def __aenter__(self) -> "FakeClient":
        FakeClient.attempts += 1
        if FakeClient.attempts == 1:
            raise aiomqtt.MqttError("connection refused")
        return self

    async def __aexit__(self, *exc: Any) -> None:
        pass

    async def subscribe(self, topic: str) -> None:
        pass

    @property
    def messages(self) -> AsyncIterator[SimpleNamespace]:
        attempt = FakeClient.attempts

        async def _gen() -> AsyncIterator[SimpleNamespace]:
            if attempt > 2:
                await asyncio.Event().wait()
            for message in FakeClient.deliver:
                yield message
            raise aiomqtt.MqttError("connection lost")

        return _gen()


def test_handler_survives_bad_messages_and_reconnects(monkeypatch: pytest.MonkeyPatch) -> None:
    published: list[str] = []

    async def fake_publish(message: str, storage: Optional[object], source: str) -> None:
        published.append(message)

    monkeypatch.setattr(
        ingest_mqtt, "_PUBLISHERS", {"heartbeat": fake_publish, "odid": fake_publish}
    )
    monkeypatch.setattr(ingest_mqtt.aiomqtt, "Client", FakeClient)
    monkeypatch.setattr(ingest_mqtt, "RECONNECT_DELAY_MIN", 0.01)
    FakeClient.attempts = 0
    FakeClient.deliver = [
        *(_message("heartbeat", payload) for payload in BAD_PAYLOADS),
        _message("unknown-topic", b"{}"),
        _message("heartbeat", json.dumps(GOOD).encode()),
    ]

    async def run() -> None:
        task = asyncio.create_task(ingest_mqtt.mqtt_handler("broker", 1883))
        while FakeClient.attempts < 3:  # refused, delivered + dropped, reconnected
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(run(), timeout=10))
    assert [json.loads(m) for m in published] == [GOOD]
