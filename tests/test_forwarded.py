"""Forwarded headers are client-controlled - only sane values are used."""

import re
import urllib.request

import pytest
from aiohttp.test_utils import make_mocked_request

from scout_sensor_demo_map.server import forwarded_host, forwarded_proto


def _base_path(url: str, headers: dict[str, str]) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as resp:
        page = resp.read().decode()
    match = re.search(r'<meta name="base-path" content="([^"]*)">', page)
    assert match, "the page has no base-path"
    return match.group(1)


@pytest.mark.parametrize(
    "prefix, expected",
    [("/map", "/map"), ("/a/b-c_1/", "/a/b-c_1"), ("/v1.2/..x", "/v1.2/..x"), ("", "")],
)
def test_valid_prefix_is_used(live_server_url: str, prefix: str, expected: str) -> None:
    assert _base_path(live_server_url, {"X-Forwarded-Prefix": prefix}) == expected


@pytest.mark.parametrize(
    "prefix",
    [
        "@evil.com",
        "/map@evil.com",
        "//evil.com",
        "/map/../x",
        ".evil.com",
        "/a b",
        "/a?b",
        "/a#b",
        "/a\\\\b",
    ],
)
def test_invalid_prefix_is_ignored(live_server_url: str, prefix: str) -> None:
    assert _base_path(live_server_url, {"X-Forwarded-Prefix": prefix}) == ""


@pytest.mark.parametrize(
    "forwarded, host, expected",
    [
        ("map.example.com", "internal:9090", "map.example.com"),
        ("map.example.com:8443", "", "map.example.com:8443"),
        ("[2001:db8::1]:443", "", "[2001:db8::1]:443"),
        ("evil.com/x", "internal:9090", "internal:9090"),
        ("a@evil.com", "internal:9090", "internal:9090"),
        ("", "bad host", "localhost"),
    ],
)
def test_forwarded_host(forwarded: str, host: str, expected: str) -> None:
    request = make_mocked_request("GET", "/", headers={"X-Forwarded-Host": forwarded, "Host": host})
    assert forwarded_host(request) == expected


@pytest.mark.parametrize(
    "proto, expected", [("https", "https"), ("HTTP", "http"), ("javascript", "http")]
)
def test_forwarded_proto(proto: str, expected: str) -> None:
    request = make_mocked_request("GET", "/", headers={"X-Forwarded-Proto": proto})
    assert forwarded_proto(request) == expected
