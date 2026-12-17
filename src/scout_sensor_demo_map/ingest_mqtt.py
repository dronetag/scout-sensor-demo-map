"""MQTT ingestion - the alternative to HTTP for brokered deployments.

Subscribes to the `odid` and `heartbeat` topics of the configured broker
and publishes every individual message onto the bus. Payloads may use the
same compression and batching as the HTTP path (see payload.py).

Ingestion must survive anything a publisher sends and a broker that goes
away: a bad message is logged and dropped, a lost connection is retried.
"""

import asyncio
import logging
from typing import Optional

import aiomqtt

from . import bus
from .payload import PayloadError, decode_messages
from .storage import MessageStorage

logger = logging.getLogger("dt.receiver.map")

RECONNECT_DELAY_MIN = 1.0  # seconds
RECONNECT_DELAY_MAX = 60.0

_PUBLISHERS = {"odid": bus.publish_odid, "heartbeat": bus.publish_heartbeat}


async def handle_message(topic: str, payload: object, storage: Optional[MessageStorage]) -> None:
    """Publish every message of one MQTT payload; drop it if it is unusable."""
    publish = _PUBLISHERS.get(topic)
    if publish is None:
        return
    raw = payload if isinstance(payload, bytes) else str(payload).encode()
    try:
        messages = decode_messages(raw, "")
    except PayloadError as exc:
        logger.warning("Dropping an undecodable MQTT %s message: %s", topic, exc)
        return
    for message in messages:
        await publish(message, storage, "mqtt")


async def mqtt_handler(
    mqtt_addr: str, mqtt_port: int, storage: Optional[MessageStorage] = None
) -> None:
    delay = RECONNECT_DELAY_MIN
    while True:
        try:
            async with aiomqtt.Client(hostname=mqtt_addr, port=mqtt_port) as client:
                await client.subscribe("odid")
                await client.subscribe("heartbeat")
                logger.info("Connected to the MQTT broker at %s:%s", mqtt_addr, mqtt_port)
                delay = RECONNECT_DELAY_MIN
                async for message in client.messages:
                    try:
                        await handle_message(message.topic.value, message.payload, storage)
                    except Exception:
                        logger.exception("Failed to process an MQTT %s message", message.topic)
        except aiomqtt.MqttError as exc:
            # warn once per outage, not on every retry of an absent broker
            log = logger.warning if delay == RECONNECT_DELAY_MIN else logger.debug
            log("MQTT broker %s:%s unavailable (%s), retrying", mqtt_addr, mqtt_port, exc)
        await asyncio.sleep(delay)
        delay = min(delay * 2, RECONNECT_DELAY_MAX)
