# Changelog

## 1.4.2 - unreleased

### Added

- Drone and aircraft popups show the GNSS altitude (WGS-84) when broadcast
- Popups show the target **category** (ASTM UA type: Aeroplane, Helicopter, Jet, Multirotor, Glider, ...) and helicopters get a helicopter map icon

### Changed

- The aviation "Flight Number" field is now correctly labeled **Callsign** (popups and the Aviation Overview)
- Python 3.12 or later is now required (was 3.10), the version ScoutOS
  ships. Python 3.10 is past its end of life.
- Dependencies updated: aiohttp 3.14.5+ (was pinned to 3.9.4, which has
  several published security issues), aiomqtt 2.5.1+ and Jinja2 3.1.6+.
  `websockets` is no longer a runtime dependency (the server never used it).
- The map library MapLibre GL JS was updated from 2.4.0 to 6.22.0. It now
  needs a browser with WebGL2 (every current browser has it). An attribution
  button (bottom right) credits MapLibre and OpenStreetMap, as the
  OpenStreetMap tile usage policy requires.
- MapLibre is now part of the package and served by the map server itself,
  instead of being loaded from the unpkg CDN. The map page no longer runs
  code from a third party, and works in networks that block unpkg (the map
  tiles still come from OpenStreetMap). The page's script is now written in
  TypeScript; installing from a git checkout needs Node.js 18+ to build it
  (release packages contain it built).
- The map page's script and styles are sent Brotli- or gzip-compressed
  (compressed once at build time): about 380 kB instead of 1.6 MB, so the
  map opens faster over slow links.

### Fixed

- On the very first page load all targets could stay gray with popups stuck
  at their initial content (while still moving): the `/state` bootstrap ran
  before the map style finished loading, so creating the path layer threw
  and skipped the rest of the message processing. Path layers are now
  created independently (retried until the style is ready) and no longer
  block timestamps, popups or list updates.
- Stopping the service left it hanging until systemd's SIGKILL: connected
  map clients kept their WebSockets open and the server waited for them
  forever. All WebSockets are now closed on shutdown, background tasks are
  awaited, and the shutdown timeout is capped at 10 s.
- **Security:** text from received messages (UASID, sensor SN, RSSI,
  technology, callsign, manufacturer/model, ...) was inserted into the page
  as HTML, so a crafted detection - POSTed to the map or broadcast over the
  air near a SCOUT - could run JavaScript in every open map. All such fields
  are now shown as plain text.
- **Security:** a small gzip-compressed request (under 1 MB) could expand
  into gigabytes and exhaust the server's memory. Bodies are now limited to
  16 MiB after decompression (HTTP answers `413`), and corrupt compressed
  or non-UTF-8 bodies are rejected with `400` instead of `500`.
- MQTT ingestion stopped for good after a single bad message (corrupt
  gzip, invalid UTF-8, pathological JSON) or a lost broker connection, and
  never started if the broker was not up yet. Bad messages are now logged
  and dropped, and the broker is reconnected with backoff (1 s up to 60 s).
- **Security:** the `/state` store only dropped old entries when someone
  opened a map, and a flood of made-up drone IDs could grow it without
  limit. Expired entries are now dropped as new ones arrive, and the store
  is capped at 10,000 detections and 1,000 sensors (oldest dropped first).
- **Security:** one map client that stopped reading its WebSocket froze
  live updates for every other map and let the server's queues grow without
  limit. Each client now has its own bounded queue and is disconnected when
  it falls too far behind; live updates for the others continue. WebSocket
  connections are limited to 200 (`503` beyond that) and only `/ws/odid` and
  `/ws/heartbeat` are accepted (`404` for anything else).
- **Security:** a crafted `X-Forwarded-Prefix` (e.g. `@evil.com`) made the
  page open its WebSockets to another host, and `X-Forwarded-Host` /
  `X-Forwarded-Proto` were used unchecked. Forwarded headers are now only
  used when they hold a plain path, a host[:port] and `http`/`https`.
- Drones or sensors whose ID is a JavaScript built-in name (`__proto__`,
  `constructor`, `toString`, ...) were mishandled or never shown, and a
  drone with the UASID `osm` collided with the base map and broke its own
  updates. Such IDs are now ordinary targets.

## 1.4.1 - 2026-07-19

### Fixed

- Drone/aircraft timestamps were shown as the raw UTC clock value: ODID timestamps arrive as naive ISO strings (no `Z`) and the browser read them as local time. They are now marked as UTC before parsing, so they convert to the browser's timezone like the sensor timestamps already did.

## 1.4.0 - 2026-07-19

### Added

- **Aviation Overview**: aircraft (ADS-B / ADS-L / OGN / UAT) get their own panel on the right with the same fields as drones plus the **Flight Number** (SelfID); drones stay in the Drone Overview on the left
- **Manufacturer and model** resolved from the ornithology `registration` field, shown in drone popups and the Drone Overview (`(best guess)` marks uncertain matches)
- **Operator position** in drone popups as a Google Maps link, and an operator marker (amber controller icon) on the map while the drone's popup is open, following live updates
- **`GET /state` endpoint**: a last-5-minutes snapshot of all sensors and detections, deduplicated by sensor SN and drone serial number (UASID) with the freshest message winning — the map loads it on every (re)connect so the current airspace appears instantly
- **Batched payloads**: bodies joining several messages with `""`, `\n` or `\r\n`, or as a JSON array, are split into individual messages (HTTP and MQTT alike)
- **Compressed payloads**: gzip (recognized by magic bytes, proxy-safe) and deflate; `/` advertises `Accept-Encoding: gzip`, which makes SCOUTs enable compression automatically
- **AutoCenter on Sensor** (default on): keeps the view fitted around the latest active sensor with at least 20 km of space on each side
- **Stale markers**: drones, planes and sensors with no data for 2 minutes turn gray and recover on fresh data
- Coordinates everywhere (sensor list, all popups) with 5 decimals as **clickable Google Maps links**; timestamps in the browser's locale format
- Clicking a drone/plane in an overview list flies to it and **opens its popup** (one open popup at a time)
- Opening view zooms to the **country derived from the browser timezone** (locale as fallback)
- README: SCOUT UI forwarder configuration guide with screenshot and help-center link, architecture diagram, and a module reference — the server is split into documented modules (`ingest_http`, `ingest_mqtt`, `payload`, `bus`, `state`, `storage`, `server`) so the project doubles as a reference for ingesting SCOUT data
- Unit tests for the wire format (batching/compression) and the state snapshot

### Changed

- **AutoCenter on Drones** now defaults to **off** and only reacts to drones, not aviation traffic; focusing any target (list click or marker click) turns both autocenter modes off
- All four panels have matching pinned header bars (Configuration, Dronetag Sensors, Drone Overview, Aviation Overview); the autocenter options moved to the Configuration panel
- Drone Overview is wider, left-aligned and scrolls on its **left** edge; Aviation Overview scrolls on the right; scrollbars are clearly visible whenever a list overflows

### Fixed

- One WebSocket client dying mid-send no longer kills live updates for every other client until restart
- An open popup survives position updates: it stays open, follows its marker and refreshes its content (sensor popups used to close on every heartbeat)
- Reconnecting cleans up the previous session's markers, paths and map sources (re-adding a known source used to throw)
- Sensor `gnss_position` is no longer reversed in place, which flipped coordinates when more than one sensor was listed
- Bottom panels can no longer grow underneath the top panels and steal their clicks
