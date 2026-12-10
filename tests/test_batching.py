"""Unit tests for batched/compressed request body handling."""

import gzip
import json
import urllib.error
import urllib.request
import zlib

import pytest

from scout_sensor_demo_map.payload import (
    PayloadError,
    PayloadTooLarge,
    decode_messages,
    decompress_body,
    split_messages,
)

MSG_A = {"sn": "A", "odid": {"BasicID": [{"UASID": "1"}]}}
MSG_B = {"sn": "B", "odid": {"BasicID": [{"UASID": "2"}]}}


def encode(*messages: dict, separator: str) -> str:
    return separator.join(json.dumps(m) for m in messages)


def parse_all(body: str) -> list[dict]:
    return [json.loads(m) for m in split_messages(body)]


def test_single_message_passes_through() -> None:
    assert parse_all(json.dumps(MSG_A)) == [MSG_A]


def test_lf_batch_is_split() -> None:
    assert parse_all(encode(MSG_A, MSG_B, separator="\n")) == [MSG_A, MSG_B]


def test_crlf_batch_is_split() -> None:
    assert parse_all(encode(MSG_A, MSG_B, separator="\r\n")) == [MSG_A, MSG_B]


def test_concatenated_batch_is_split() -> None:
    # SCOUT's "nothing" separator concatenates the JSON objects back to back
    assert parse_all(encode(MSG_A, MSG_B, separator="")) == [MSG_A, MSG_B]


def test_json_array_batch_is_split() -> None:
    assert parse_all(json.dumps([MSG_A, MSG_B])) == [MSG_A, MSG_B]


def test_trailing_newline_is_ignored() -> None:
    assert parse_all(encode(MSG_A, MSG_B, separator="\n") + "\n") == [MSG_A, MSG_B]


def test_invalid_json_passes_through_whole() -> None:
    assert split_messages("not json at all") == ["not json at all"]


def test_gzip_body_is_decompressed() -> None:
    raw = json.dumps(MSG_A).encode()
    assert decompress_body(gzip.compress(raw), "gzip") == raw


def test_gzip_recognized_without_header() -> None:
    # proxies may strip Content-Encoding - the gzip magic bytes are enough
    raw = json.dumps(MSG_A).encode()
    assert decompress_body(gzip.compress(raw), "") == raw


def test_deflate_body_is_decompressed() -> None:
    raw = json.dumps(MSG_A).encode()
    assert decompress_body(zlib.compress(raw), "deflate") == raw


def test_plain_body_is_untouched() -> None:
    assert decompress_body(b"plain", "") == b"plain"


def test_concatenated_gzip_members_are_all_decompressed() -> None:
    assert decompress_body(gzip.compress(b"ab") + gzip.compress(b"cd"), "") == b"abcd"


def test_decompression_stops_at_limit() -> None:
    bomb = gzip.compress(b" " * 10_000_000)  # ~10 kB expanding to 10 MB
    assert len(decompress_body(bomb, "", limit=10_000_000)) == 10_000_000
    with pytest.raises(PayloadTooLarge):
        decompress_body(bomb, "", limit=1_000_000)
    with pytest.raises(PayloadTooLarge):  # the limit spans all gzip members
        decompress_body(gzip.compress(b" " * 600) * 2, "", limit=1_000)
    with pytest.raises(PayloadTooLarge):
        decompress_body(zlib.compress(b" " * 2_000), "deflate", limit=1_000)


@pytest.mark.parametrize(
    "raw, encoding",
    [
        (gzip.compress(b"{}")[:-6], ""),  # truncated
        (b"\x1f\x8b not really gzip", ""),
        (b"not deflate", "deflate"),
        (b"\xff\xfe not utf-8", ""),
    ],
)
def test_corrupt_bodies_raise_payload_error(raw: bytes, encoding: str) -> None:
    with pytest.raises(PayloadError):
        decode_messages(raw, encoding)


def _post_status(url: str, data: bytes) -> int:
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, data=data, method="POST"), timeout=10
        ):
            return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def test_http_rejects_bombs_and_corrupt_bodies(live_server_url: str) -> None:
    bomb = gzip.compress(b" " * 100_000_000)  # ~100 kB on the wire, 100 MB inflated
    assert _post_status(f"{live_server_url}/odid", bomb) == 413
    assert _post_status(f"{live_server_url}/heartbeat", b"\x1f\x8b garbage") == 400
    assert _post_status(f"{live_server_url}/odid", gzip.compress(json.dumps(MSG_A).encode())) == 200
