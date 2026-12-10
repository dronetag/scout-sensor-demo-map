"""SCOUT wire-format handling: transport compression and message batching.

SCOUT's JSON+ODIDv2 forwarder may gzip payloads and may batch several JSON
messages into one body - joined with "", "\\n" or "\\r\\n", or as a JSON
array. These helpers turn any such body back into individual JSON messages
and are shared by every ingestion path.
"""

import json
import logging
import zlib

logger = logging.getLogger("dt.receiver.map")


# Upper bound of a decompressed body. SCOUT batches stay far below this; it
# only stops a small "gzip bomb" from expanding into gigabytes of memory.
MAX_DECOMPRESSED_SIZE = 16 * 1024 * 1024

_GZIP_WBITS = 16 + zlib.MAX_WBITS


class PayloadError(ValueError):
    """The body cannot be turned into messages (corrupt compression, not UTF-8)."""


class PayloadTooLarge(PayloadError):
    """The body decompresses to more than MAX_DECOMPRESSED_SIZE."""


def _inflate(raw: bytes, wbits: int, limit: int) -> bytes:
    """Decompress raw (all concatenated gzip members for gzip), refusing to
    produce more than limit bytes."""
    out = bytearray()
    data = raw
    while data:
        decompressor = zlib.decompressobj(wbits)
        out += decompressor.decompress(data, limit + 1 - len(out))
        if len(out) > limit or decompressor.unconsumed_tail:
            raise PayloadTooLarge(f"body decompresses to more than {limit} bytes")
        if not decompressor.eof:
            raise PayloadError("truncated compressed body")
        data = decompressor.unused_data if wbits == _GZIP_WBITS else b""
    return bytes(out)


def decompress_body(raw: bytes, content_encoding: str, limit: int = MAX_DECOMPRESSED_SIZE) -> bytes:
    """Undo the transport compression of a request body.

    Gzip is recognized by its magic bytes so it works whether or not the
    Content-Encoding header survived proxies; deflate is header-driven.
    Raises PayloadTooLarge above limit bytes and PayloadError when the
    compressed data is corrupt.
    """
    try:
        if raw[:2] == b"\x1f\x8b":
            return _inflate(raw, _GZIP_WBITS, limit)
        if content_encoding == "deflate":
            return _inflate(raw, zlib.MAX_WBITS, limit)
    except zlib.error as exc:
        raise PayloadError(f"corrupt compressed body: {exc}") from exc
    return raw


def decode_messages(raw: bytes, content_encoding: str) -> list[str]:
    """Decompress, decode and split a body into individual JSON messages."""
    try:
        body = decompress_body(raw, content_encoding).decode()
    except UnicodeDecodeError as exc:
        raise PayloadError(f"body is not UTF-8: {exc}") from exc
    return split_messages(body)


def split_messages(body: str) -> list[str]:
    """Split a possibly batched request body into individual JSON messages.

    SCOUT's batching joins messages with "", "\\n" or "\\r\\n", or wraps them
    in a JSON array - a raw_decode loop handles all of those (and a plain
    single message). A body that is not valid JSON is passed through whole.
    """
    decoder = json.JSONDecoder()
    messages: list[str] = []
    index, end = 0, len(body)
    try:
        while index < end:
            while index < end and body[index] in " \t\r\n":
                index += 1
            if index >= end:
                break
            value, index = decoder.raw_decode(body, index)
            if isinstance(value, list):
                messages.extend(json.dumps(item, separators=(",", ":")) for item in value)
            else:
                messages.append(json.dumps(value, separators=(",", ":")))
    except json.JSONDecodeError:
        logger.warning("Received a body that is not (batched) JSON; passing through unsplit")
        return [body]
    except (RecursionError, ValueError) as exc:
        # valid-looking JSON Python refuses: absurdly deep nesting, huge ints
        raise PayloadError(f"unprocessable JSON: {exc}") from exc
    return messages
