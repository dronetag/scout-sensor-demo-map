"""Last-minutes snapshot of the airspace for the /state bootstrap endpoint."""

import json
import logging
import time
from collections import OrderedDict

logger = logging.getLogger("dt.receiver.map")


class RecentState:
    """The freshest message per sensor (sn) and per detection (UASID) from the
    last WINDOW seconds, so a newly opened map starts populated instantly.

    Memory is bounded: entries are kept oldest-first, expired ones are
    dropped on every insert, and beyond MAX_* entries the oldest go first -
    so a flood of made-up UASIDs cannot grow the store (or /state) forever.
    """

    WINDOW = 300.0  # seconds
    MAX_DETECTIONS = 10_000
    MAX_HEARTBEATS = 1_000

    def __init__(self) -> None:
        self._detections: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._heartbeats: OrderedDict[str, tuple[float, object]] = OrderedDict()

    _now = staticmethod(time.time)  # replaceable in tests

    def _prune(self, store: "OrderedDict[str, tuple[float, object]]") -> None:
        deadline = self._now() - self.WINDOW
        while store and next(iter(store.values()))[0] < deadline:
            store.popitem(last=False)

    def _put(
        self, store: "OrderedDict[str, tuple[float, object]]", key: str, value: object, limit: int
    ) -> None:
        store.pop(key, None)  # re-insert so the store stays ordered by time
        store[key] = (self._now(), value)
        self._prune(store)
        while len(store) > limit:
            store.popitem(last=False)

    def add_odid(self, message: str) -> None:
        try:
            parsed = json.loads(message)
            uasid = parsed["odid"]["BasicID"][0]["UASID"]  # the map keys detections the same way
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            return  # not a detection the map could show - nothing to remember
        if uasid:
            self._put(self._detections, str(uasid), parsed, self.MAX_DETECTIONS)

    def add_heartbeat(self, message: str) -> None:
        try:
            parsed = json.loads(message)
            sn = parsed["sn"]
        except (json.JSONDecodeError, KeyError, TypeError):
            return
        if sn:
            self._put(self._heartbeats, str(sn), parsed, self.MAX_HEARTBEATS)

    def snapshot(self) -> dict[str, list[object]]:
        self._prune(self._detections)
        self._prune(self._heartbeats)
        return {
            "heartbeat": [
                {"received_at": received_at, "message": payload}
                for received_at, payload in self._heartbeats.values()
            ],
            "odid": [
                {"received_at": received_at, "message": payload}
                for received_at, payload in self._detections.values()
            ],
        }


recent_state = RecentState()
