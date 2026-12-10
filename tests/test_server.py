import json
import urllib.request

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
    heartbeat = {"sn": f"{tag}{XSS}", "gnss_position": [50.07, 14.46],
                 "gnss_satellites": XSS, "receivers": XSS, "timestamp": 1789000000}
    odid = {"sn": "S", "rssi": XSS, "tech": XSS,
            "registration": {"maker": XSS, "model": XSS, "certain": True},
            "odid": {"BasicID": [{"UAType": XSS, "UASID": f"{tag}{XSS}"}],
                     "Location": {"Latitude": 50.08, "Longitude": 14.47, "AltitudeGeo": XSS,
                                  "Timestamp": "2026-01-01T12:00:00"},
                     "System": {"OperatorLatitude": 50.09, "OperatorLongitude": 14.48}}}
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


def test_maplibre_is_loaded_with_integrity(live_server_url: str, page: Page) -> None:
    # a wrong integrity hash would make the browser refuse MapLibre entirely
    page.goto(live_server_url)
    expect(page.locator("#map canvas")).to_be_visible(timeout=10000)
    assert page.evaluate("typeof maplibregl") == "object"
    for selector in ['script[src*="maplibre-gl"]', 'link[href*="maplibre-gl"]']:
        assert page.locator(selector).get_attribute("integrity", timeout=1000)
