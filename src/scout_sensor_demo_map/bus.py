"""The in-process message bus between ingestion and the WebSocket clients.

Both ingestion paths (see ingest_http.py and ingest_mqtt.py) publish every
individual message here; publishing persists it (optional), remembers it in
RecentState for the /state endpoint and queues it for the `broadcast` tasks
that fan it out to the connected WebSocket clients.

Every queue is bounded and nothing here waits for a client: each client has
its own outbox drained by its own sender, so one client that stops reading
cannot stall live updates for everyone or grow memory without limit - it is
disconnected once its outbox overflows.
"""

import asyncio
import logging
from typing import Optional, Set

from aiohttp import web

from .state import recent_state
from .storage import MessageStorage

logger = logging.getLogger("dt.receiver.map")

BUS_QUEUE_SIZE = 10_000  # messages waiting for the broadcast task
CLIENT_QUEUE_SIZE = 1_000  # messages waiting for one WebSocket client
MAX_CLIENTS = 200  # concurrent WebSocket connections, both types together


class Client:
    """One connected WebSocket map client and its outbox."""

    def __init__(self, ws: web.WebSocketResponse, transport: Optional[asyncio.Transport]) -> None:
        self.ws = ws
        self._transport = transport
        self.outbox: asyncio.Queue[str] = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)

    def offer(self, message: str) -> bool:
        """Queue a message; False when the client does not keep up."""
        try:
            self.outbox.put_nowait(message)
        except asyncio.QueueFull:
            return False
        return True

    def drop(self) -> None:
        """Cut the connection without a close handshake - a client that does
        not read would not complete one."""
        if self._transport is not None:
            self._transport.abort()

    async def send_forever(self) -> None:
        while True:
            message = await self.outbox.get()
            await self.ws.send_str(message)


# Queues for incoming ODID and heartbeat messages
odid_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=BUS_QUEUE_SIZE)
heartbeat_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=BUS_QUEUE_SIZE)

# Sets of active WebSocket clients
odid_clients: Set[Client] = set()
heartbeat_clients: Set[Client] = set()


def client_count() -> int:
    return len(odid_clients) + len(heartbeat_clients)


def _enqueue(queue: "asyncio.Queue[str]", message: str, kind: str) -> None:
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        logger.warning("%s broadcast queue full, dropping a message", kind)


async def publish_odid(message: str, storage: Optional[MessageStorage], source: str) -> None:
    if storage is not None:
        storage.write_odid(message, source)
    recent_state.add_odid(message)
    _enqueue(odid_queue, message, "ODID")
    logger.debug("%s ODID data received: %s", source.upper(), message)


async def publish_heartbeat(message: str, storage: Optional[MessageStorage], source: str) -> None:
    if storage is not None:
        storage.write_heartbeat(message, source)
    recent_state.add_heartbeat(message)
    _enqueue(heartbeat_queue, message, "Heartbeat")
    logger.debug("%s HEARTBEAT data received: %s", source.upper(), message)


async def broadcast(queue: "asyncio.Queue[str]", clients: Set[Client]) -> None:
    while True:
        message = await queue.get()
        for client in list(clients):
            if not client.offer(message):
                logger.warning("Disconnecting a WebSocket client that does not keep up")
                clients.discard(client)
                client.drop()
        # let the senders run - a burst (one big batch) must not overflow the
        # outboxes of clients that are perfectly able to keep up
        await asyncio.sleep(0)
