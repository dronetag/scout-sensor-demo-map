import gzip
import json
import urllib.request

import pytest
from playwright.sync_api import Page, expect


def test_page_loads(live_server_url: str, page: Page) -> None:
    page.goto(live_server_url)
    expect(page.locator("#map")).to_be_visible()
    expect(page.locator("#connect-button")).to_be_visible()
    expect(page.locator("#receiver-status")).to_be_visible()


def test_websockets_connect(live_server_url: str, page: Page) -> None:
    page.goto(live_server_url)
    expect(page.locator("#odid-status")).to_contain_text("Connected", timeout=5000)
    expect(page.locator("#heartbeat-status")).to_contain_text("Connected", timeout=5000)


# Message fields come from the radio / the network and may be crafted
XSS = '<img src=x onerror="window.__xss = (window.__xss || 0) + 1">'


def _post(url: str, body: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    urllib.request.urlopen(req, timeout=5).read()


def _crafted_messages(tag: str) -> tuple[dict, dict]:
    heartbeat = {
        "sn": f"{tag}{XSS}",
        "gnss_position": [50.07, 14.46],
        "gnss_satellites": XSS,
        "receivers": XSS,
        "timestamp": 1789000000,
    }
    odid = {
        "sn": "S",
        "rssi": XSS,
        "tech": XSS,
        "registration": {"maker": XSS, "model": XSS, "certain": True},
        "odid": {
            "BasicID": [{"UAType": XSS, "UASID": f"{tag}{XSS}"}],
            "Location": {
                "Latitude": 50.08,
                "Longitude": 14.47,
                "AltitudeGeo": XSS,
                "Timestamp": "2026-01-01T12:00:00",
            },
            "System": {"OperatorLatitude": 50.09, "OperatorLongitude": 14.48},
        },
    }
    return heartbeat, odid


def test_crafted_fields_are_rendered_as_text(live_server_url: str, page: Page) -> None:
    # one set through the /state bootstrap, one live over the WebSockets
    heartbeat, odid = _crafted_messages("BOOT")
    _post(f"{live_server_url}/heartbeat", heartbeat)
    _post(f"{live_server_url}/odid", odid)
    page.goto(live_server_url)
    expect(page.locator("#odid-status")).to_contain_text("Connected", timeout=5000)
    expect(page.locator("#heartbeat-status")).to_contain_text("Connected", timeout=5000)
    heartbeat, odid = _crafted_messages("LIVE")
    _post(f"{live_server_url}/heartbeat", heartbeat)
    _post(f"{live_server_url}/odid", odid)

    for tag in ("BOOT", "LIVE"):
        expect(page.locator("#drone-list")).to_contain_text(f"{tag}{XSS}", timeout=5000)
        expect(page.locator("#receiver-list")).to_contain_text(f"SN: {tag}{XSS}", timeout=5000)
    # open a popup too - its HTML is only attached to the page when opened
    page.locator("#drone-list li", has_text="LIVE").click()
    expect(page.locator(".maplibregl-popup")).to_contain_text(f"UASID: LIVE{XSS}")
    page.wait_for_timeout(500)  # give a would-be onerror a chance to fire
    assert page.evaluate("window.__xss") is None
    assert page.locator("#drone-list img, #receiver-list img, .maplibregl-popup img").count() == 0


def test_map_page_loads_only_its_own_scripts(live_server_url: str, page: Page) -> None:
    # MapLibre is bundled into the package - no script or style from a CDN
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(live_server_url)
    expect(page.locator("#map canvas")).to_be_visible(timeout=10000)
    page.wait_for_function("window.scoutMap?.map.loaded()", timeout=10000)
    sources = page.evaluate(
        "[...document.querySelectorAll('script[src], link[rel=stylesheet]')]"
        ".map((e) => e.src || e.href)"
    )
    assert sources
    assert all(src.startswith(f"{live_server_url}/static/") for src in sources), sources
    assert errors == []


def test_static_assets_are_served(live_server_url: str) -> None:
    for name, content_type in [
        ("app.js", "javascript"),
        ("app.css", "text/css"),
        ("maplibre-gl-worker.js", "javascript"),
    ]:
        with urllib.request.urlopen(f"{live_server_url}/static/{name}") as resp:
            assert resp.status == 200
            # browsers refuse module scripts and workers of any other type
            assert content_type in resp.headers["Content-Type"], name


SPECIAL_KEYS = ["__proto__", "constructor", "toString", "hasOwnProperty", "osm"]


def test_special_ids_are_ordinary_targets(live_server_url: str, page: Page) -> None:
    # IDs that are JS object built-ins or the base map's own source id
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type in ("warning", "error") else None,
    )
    page.goto(live_server_url)
    expect(page.locator("#odid-status")).to_contain_text("Connected", timeout=5000)
    expect(page.locator("#map canvas")).to_be_visible(timeout=10000)
    page.wait_for_function("window.scoutMap?.map.loaded()", timeout=10000)
    for i, key in enumerate(SPECIAL_KEYS):
        _post(
            f"{live_server_url}/heartbeat",
            {
                "sn": key,
                "gnss_position": [50.0, 14.0 + i],
                "gnss_satellites": 9,
                "receivers": 1,
                "timestamp": 1789000000,
            },
        )
        _post(
            f"{live_server_url}/odid",
            {
                "sn": "S",
                "rssi": -70,
                "tech": "B4",
                "odid": {
                    "BasicID": [{"UAType": key, "UASID": key}],
                    "Location": {
                        "Latitude": 50.1,
                        "Longitude": 14.0 + i,
                        "Timestamp": "2026-01-01T12:00:00",
                    },
                },
            },
        )
    for key in SPECIAL_KEYS:
        expect(page.locator(f'[id="drone-{key}"]')).to_contain_text(key, timeout=5000)
        expect(page.locator(f'[id="receiver-{key}"]')).to_contain_text(f"SN: {key}")
    assert page.evaluate("Object.keys(scoutMap.uasPaths).length") >= len(SPECIAL_KEYS)
    assert page.evaluate("Object.keys(scoutMap.receivers).length") >= len(SPECIAL_KEYS)
    # every drone got its own path source and the base map is untouched
    assert page.evaluate("scoutMap.map.getSource('osm').type") == "raster"
    for key in SPECIAL_KEYS:
        assert page.evaluate(
            f"!!scoutMap.map.getSource(scoutMap.pathSourceId({json.dumps(key)}))"
        ), key
    page.locator('[id="drone-constructor"]').click()
    expect(page.locator(".maplibregl-popup")).to_contain_text("Category: Unknown (constructor)")
    relevant = [e for e in errors if "Could not" in e or "Error" in e]
    assert relevant == []


@pytest.mark.parametrize("encoding", ["br", "gzip"])
def test_static_assets_are_sent_compressed(live_server_url: str, encoding: str) -> None:
    # pre-compressed by the frontend build, picked by the server per request
    url = f"{live_server_url}/static/app.js?v=1"
    with urllib.request.urlopen(url) as resp:
        plain = resp.read()
        assert resp.headers.get("Content-Encoding") is None
    headers = {"Accept-Encoding": f"{encoding}, deflate"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as resp:
        body = resp.read()
        assert resp.headers["Content-Encoding"] == encoding
        assert "javascript" in resp.headers["Content-Type"]
        assert "Accept-Encoding" in resp.headers["Vary"]
    assert len(body) < len(plain) / 3
    if encoding == "gzip":
        assert gzip.decompress(body) == plain
