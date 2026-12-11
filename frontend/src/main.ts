// The map page: live drones, aircraft and sensors from the server's
// WebSockets, on an OpenStreetMap base map.

import "maplibre-gl/dist/maplibre-gl.css";
import type { FeatureCollection } from "geojson";
import { type GeoJSONSource, type LngLatLike, Map as MapLibreMap, Marker, Popup, setWorkerUrl } from "maplibre-gl";

import {
  categoryLabel,
  escapeHtml,
  isAviationTech,
  markerIcon,
  parseUtcTimestamp,
  positionLink,
} from "./format";
import { localeCountryBounds } from "./locale";
import type { Detection, Heartbeat, Registration, State } from "./messages";

/** [longitude, latitude], the order MapLibre wants */
type LngLat = [number, number];

/** A drone or aircraft on the map, keyed by its UASID */
interface Target {
  path: LngLat[];
  lastSeen: number;
  marker: Marker;
  popup: Popup;
  uaType?: number;
  registration?: Registration;
  /** Callsign (aviation only) */
  flight?: string;
  /** Operator (pilot) position [latitude, longitude] (drones only) */
  operator?: [number, number];
  /** Shown only while the target's popup is open */
  operatorMarker?: Marker | null;
}

/** A sensor on the map, keyed by its SN */
interface Receiver {
  data: Heartbeat;
  lastSeen: number;
  marker: Marker | null;
  popup: Popup | null;
  /** The map was centered on this sensor already (AutoCenter on Sensor) */
  centered?: boolean;
}

// MapLibre's worker lies next to this script (copied there by build.mjs);
// it gets the same ?v= version, so a new release is never mixed with a
// cached old worker
const workerUrl = new URL("./maplibre-gl-worker.js", import.meta.url);
workerUrl.search = new URL(import.meta.url).search;
setWorkerUrl(workerUrl.href);

// The X-Forwarded-Prefix path the page is served under, set by the server
const BASE_PATH = document.querySelector<HTMLMetaElement>('meta[name="base-path"]')?.content ?? "";

// Markers with no fresh data for 2 minutes turn gray
const STALE_AFTER_MS = 2 * 60 * 1000;

function element<T extends HTMLElement = HTMLElement>(id: string): T {
  const found = document.getElementById(id);
  if (!found) {
    throw new Error(`The page has no #${id}`);
  }
  return found as T;
}

const ui = {
  connectionUrl: element<HTMLInputElement>("connection-url"),
  connectButton: element<HTMLButtonElement>("connect-button"),
  connectionStatus: element("connection-status"),
  odidStatus: element("odid-status"),
  heartbeatStatus: element("heartbeat-status"),
  autocenter: element<HTMLInputElement>("autocenter"),
  autocenterSensor: element<HTMLInputElement>("autocenter-sensor"),
  activeReceivers: element("active-receivers"),
  receiverList: element("receiver-list"),
  droneList: element("drone-list"),
  aviationList: element("aviation-list"),
};

// Initialize the map with OSM road tiles
const map = new MapLibreMap({
  container: "map",
  style: {
    version: 8,
    sources: {
      osm: {
        type: "raster",
        tiles: [
          "https://a.tile.openstreetmap.org/{z}/{x}/{y}.png",
          "https://b.tile.openstreetmap.org/{z}/{x}/{y}.png",
          "https://c.tile.openstreetmap.org/{z}/{x}/{y}.png",
        ],
        tileSize: 256,
        // required by the OSM tile usage policy
        attribution:
          '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> contributors',
      },
    },
    layers: [{ id: "osm-layer", type: "raster", source: "osm", paint: {} }],
  },
  center: [12.0817, 50.13971],
  zoom: 4,
});

// Keyed by values from the messages - prototype-less objects, so a UASID or
// SN such as "__proto__" or "constructor" is just a key
let uasPaths: Record<string, Target> = Object.create(null);
let receivers: Record<string, Receiver> = Object.create(null);

let odidWs: WebSocket | null = null;
let heartbeatWs: WebSocket | null = null;
let centerAutomatically = false; // AutoCenter on Drones
let centerOnSensor = true; // AutoCenter on Sensor

// MapLibre source/layer ids of a drone's path - prefixed so a UASID can never
// collide with the base map's "osm" source or layer
function pathSourceId(uasid: string): string {
  return `uas-path:${uasid}`;
}

function pathLayerId(uasid: string): string {
  return `uas-path-line:${uasid}`;
}

function pathGeoJSON(path: LngLat[]): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: path } }],
  };
}

// A round marker with an emoji icon
function markerElement(icon: string, size: number, fontSize: number, background: string): HTMLDivElement {
  const div = document.createElement("div");
  div.innerText = icon;
  Object.assign(div.style, {
    fontSize: `${fontSize}px`,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    width: `${size}px`,
    height: `${size}px`,
    backgroundColor: background,
    border: "2px solid black",
    borderRadius: "50%",
    boxShadow: "0 0 3px rgba(0,0,0,0.3)",
    cursor: "pointer",
  });
  return div;
}

function flyToLinear(center: LngLatLike, speed: number, zoom: number): void {
  map.flyTo({ center, essential: true, speed, curve: 1, zoom, easing: (t) => t });
}

// Zoom in when far out, otherwise keep the zoom
function focusZoom(): number {
  return map.getZoom() < 6 ? 12 : map.getZoom();
}

function setConnectionStatus(text: string): void {
  ui.connectionStatus.innerHTML = `<strong>Connection Status: ${text}</strong>`;
}

function setSocketStatus(target: HTMLElement, name: string, color: string, text: string): void {
  target.innerHTML = `${name} WebSocket: <span style="color: ${color};">${text}</span>`;
}

function connect(): void {
  const connectionUrl = ui.connectionUrl.value.trim();

  let hostname: string;
  let port: string;
  let protocol: "ws" | "wss";
  let basePath: string;
  if (connectionUrl) {
    // User provided an explicit URL - honour it as-is
    const url = new URL(connectionUrl);
    hostname = url.hostname;
    protocol = url.protocol === "https:" ? "wss" : "ws";
    port = url.port || (url.protocol === "https:" ? "443" : "80");
    basePath = url.pathname.replace(/\/$/, "");
  } else {
    // Use current page origin + server-injected prefix
    hostname = window.location.hostname;
    protocol = window.location.protocol === "https:" ? "wss" : "ws";
    port = window.location.port || (window.location.protocol === "https:" ? "443" : "80");
    basePath = BASE_PATH;
  }

  const wsUrl = `${protocol}://${hostname}:${port}${basePath}/ws`;
  const stateUrl = `${protocol === "wss" ? "https" : "http"}://${hostname}:${port}${basePath}/state`;

  console.log("WebSocket URL:", wsUrl);
  if (odidWs || heartbeatWs) {
    // Disconnect; a click once both are closed connects again
    odidWs?.close();
    heartbeatWs?.close();
    setConnectionStatus("Disconnecting");
    return;
  }
  setConnectionStatus("Connecting...");

  // Remove markers, paths and sources of the previous connection
  for (const [uasid, target] of Object.entries(uasPaths)) {
    target.operatorMarker?.remove();
    target.marker.remove();
    if (map.getLayer(pathLayerId(uasid))) {
      map.removeLayer(pathLayerId(uasid));
    }
    if (map.getSource(pathSourceId(uasid))) {
      map.removeSource(pathSourceId(uasid));
    }
  }
  for (const receiver of Object.values(receivers)) {
    receiver.marker?.remove();
  }
  uasPaths = Object.create(null);
  receivers = Object.create(null);

  ui.droneList.innerHTML = "";
  ui.aviationList.innerHTML = "";
  ui.receiverList.innerHTML = "";
  ui.activeReceivers.innerHTML = "0 active";

  const odid = new WebSocket(`${wsUrl}/odid`);
  const heartbeat = new WebSocket(`${wsUrl}/heartbeat`);
  odidWs = odid;
  heartbeatWs = heartbeat;

  const sockets: [WebSocket, HTMLElement, string, (event: MessageEvent<string>) => void][] = [
    [odid, ui.odidStatus, "ODID", onOdidMessage],
    [heartbeat, ui.heartbeatStatus, "Heartbeat", onHeartbeatMessage],
  ];
  for (const [ws, status, name, onMessage] of sockets) {
    setSocketStatus(status, name, "orange", "Connecting...");
    ws.onopen = () => {
      setSocketStatus(status, name, "green", "Connected");
      setConnectionStatus("Connected");
      ui.connectButton.innerText = "disconnect";
    };
    ws.onclose = () => {
      setSocketStatus(status, name, "red", "Disconnected");
      if (ws === odidWs) {
        odidWs = null;
      } else if (ws === heartbeatWs) {
        heartbeatWs = null;
      }
      setConnectionStatus("Disconnected");
      ui.connectButton.innerText = "connect";
    };
    ws.onerror = () => setSocketStatus(status, name, "orange", "Error");
    ws.onmessage = onMessage;
  }

  // Load the current state (last 5 minutes, one entry per sensor and per
  // UASID) so the map is populated instantly
  fetch(stateUrl)
    .then((resp) => resp.json() as Promise<State>)
    .then((state) => {
      for (const entry of state.heartbeat) {
        try {
          processHeartbeat(entry.message, entry.received_at * 1000);
        } catch (e) {
          console.warn("Could not process stored heartbeat:", e);
        }
      }
      for (const entry of state.odid) {
        try {
          processDetection(entry.message, entry.received_at * 1000);
        } catch (e) {
          console.warn("Could not process stored detection:", e);
        }
      }
    })
    .catch((e: unknown) => console.warn("Could not load the current state:", e));
}

// A websocket message may carry several newline-separated JSON messages
// (batching), process every one
function onOdidMessage(event: MessageEvent<string>): void {
  for (const line of event.data.trim().split("\n")) {
    if (!line.trim()) {
      continue;
    }
    try {
      processDetection(JSON.parse(line) as Detection);
    } catch (e) {
      console.warn("Could not process ODID message:", e, line);
    }
  }
}

function onHeartbeatMessage(event: MessageEvent<string>): void {
  try {
    processHeartbeat(JSON.parse(event.data) as Heartbeat);
  } catch (e) {
    console.warn("Could not process heartbeat message:", e, event.data);
  }
}

function createTarget(uasid: string, position: LngLat, uaType: unknown, isAviation: boolean, receivedAt: number): Target {
  const icon = markerElement(markerIcon(uaType, isAviation), 36, 20, "white");
  // Inspecting a target means the map should stop jumping away
  icon.addEventListener("click", disableAutocenter);

  // While the popup is open, the drone's operator position (when known) is
  // shown as an extra marker
  const popup = new Popup().setHTML(`<b>UASID: ${escapeHtml(uasid)}</b><br>Path of the drone`);
  popup.on("open", () => showOperatorMarker(uasid));
  popup.on("close", () => hideOperatorMarker(uasid));

  return {
    path: [],
    lastSeen: receivedAt,
    marker: new Marker({ element: icon }).setLngLat(position).addTo(map).setPopup(popup),
    popup,
  };
}

function processDetection(detection: Detection, receivedAt = Date.now()): void {
  const basicId = detection.odid?.BasicID?.[0];
  const uasid = basicId?.UASID;
  if (!uasid) {
    return; // Ignore if no UASID
  }

  const location = detection.odid?.Location;
  const lat = location?.Latitude;
  const lon = location?.Longitude;
  if (!location || !lat || !lon) {
    return;
  }
  const position: LngLat = [lon, lat];
  const isAviation = isAviationTech(detection.tech);
  const uaType = basicId.UAType;

  const target = uasPaths[uasid] ?? (uasPaths[uasid] = createTarget(uasid, position, uaType, isAviation, receivedAt));
  // GeoJSON source + line layer for the path; may be deferred if the map
  // style is still loading
  ensurePathLayer(uasid);

  target.path.push(position);
  target.marker.setLngLat(position);

  const pathSource = map.getSource<GeoJSONSource>(pathSourceId(uasid));
  if (pathSource) {
    void pathSource.setData(pathGeoJSON(target.path));
  }

  target.lastSeen = receivedAt;

  // Remember the category and keep the marker icon matching it
  if (uaType != null) {
    target.uaType = uaType;
    const icon = markerIcon(uaType, isAviation);
    const markerElement = target.marker.getElement();
    if (markerElement.innerText !== icon) {
      markerElement.innerText = icon;
    }
  }

  // Remember the last known registration (maker/model) and callsign - they
  // only arrive on some of the messages
  if (detection.registration) {
    target.registration = detection.registration;
  }
  const callsign = detection.odid?.SelfID?.Desc;
  if (isAviation && typeof callsign === "string" && callsign) {
    target.flight = callsign.trim();
  }
  // Operator position comes in the System message (0/0 = unknown)
  const system = detection.odid?.System;
  if (!isAviation && system?.OperatorLatitude && system.OperatorLongitude) {
    target.operator = [system.OperatorLatitude, system.OperatorLongitude];
    if (target.operatorMarker) {
      target.operatorMarker.setLngLat([system.OperatorLongitude, system.OperatorLatitude]);
    } else if (target.popup.isOpen()) {
      showOperatorMarker(uasid); // operator became known while the popup is open
    }
  }

  let popupContent = `
    <strong>UASID:</strong> ${escapeHtml(uasid)}<br>
    <strong>RSSI:</strong> ${escapeHtml(detection.rssi)} dBm<br>
    <strong>Technology:</strong> ${escapeHtml(detection.tech)}<br>
    <strong>Position:</strong> ${positionLink(lat, lon)}<br>
    <strong>Timestamp:</strong> ${parseUtcTimestamp(location.Timestamp).toLocaleString()}
  `;
  if (target.uaType != null) {
    popupContent += `<br><strong>Category:</strong> ${escapeHtml(categoryLabel(target.uaType, isAviation))}`;
  }
  if (location.AltitudeGeo != null) {
    popupContent += `<br><strong>GNSS Altitude (WGS-84):</strong> ${escapeHtml(location.AltitudeGeo)} m`;
  }
  if (isAviation && target.flight) {
    popupContent += `<br><strong>Callsign:</strong> ${escapeHtml(target.flight)}`;
  }
  if (!isAviation && target.operator) {
    popupContent += `<br><strong>Operator:</strong> ${positionLink(...target.operator)}`;
  }
  if (!isAviation && target.registration) {
    popupContent += `<br>${registrationHtml(target.registration, true)}`;
  }
  // Update the content in place - replacing the popup would close an open
  // one; an open popup follows the marker to its updated position by itself
  target.popup.setHTML(popupContent);

  updateOverviewList(uasid, target, detection, isAviation);
  refreshStaleness();

  // Bring a drone into view when it is out of it (drones only)
  if (!isAviation && centerAutomatically && (!map.getBounds().contains(position) || map.getZoom() < 6.0)) {
    flyToLinear(position, 0.5, 12);
  }
}

function registrationHtml(registration: Registration, bold: boolean): string {
  const label = (text: string) => (bold ? `<strong>${text}:</strong>` : `${text}:`);
  const guess = registration.certain === false ? " (best guess)" : "";
  return `${label("Manufacturer")} ${escapeHtml(registration.maker)}<br>
    ${label("Model")} ${escapeHtml(registration.model)}${guess}`;
}

// A click on a link inside a list item opens the link only, without also
// flying the map to the item
function isLinkClick(event: MouseEvent): boolean {
  return event.target instanceof Element && event.target.closest("a") !== null;
}

function updateOverviewList(uasid: string, target: Target, detection: Detection, isAviation: boolean): void {
  const listElement = isAviation ? ui.aviationList : ui.droneList;
  const itemId = `${isAviation ? "aviation" : "drone"}-${uasid}`;
  let listItem = document.getElementById(itemId);
  if (!listItem) {
    listItem = document.createElement("li");
    listItem.id = itemId;
    listElement.appendChild(listItem);
  }

  let content = `
    <strong>${escapeHtml(uasid)}</strong><br>
    RSSI: ${escapeHtml(detection.rssi)} dBm<br>
    Tech: ${escapeHtml(detection.tech)}<br>
    Timestamp: ${parseUtcTimestamp(detection.odid?.Location?.Timestamp).toLocaleString()}
  `;
  if (isAviation && target.flight) {
    content += `<br>Callsign: ${escapeHtml(target.flight)}`;
  }
  if (!isAviation && target.registration) {
    content += `<br>${registrationHtml(target.registration, false)}`;
  }
  listItem.innerHTML = content;

  // Center the map on the target's marker and open its popup
  listItem.onclick = (event) => {
    const current = uasPaths[uasid];
    if (!current || isLinkClick(event)) {
      return;
    }
    disableAutocenter(); // focusing a target - stop re-centering elsewhere
    flyToLinear(current.marker.getLngLat(), 1, focusZoom());
    closeAllPopups(current.popup); // one open popup at a time
    if (!current.popup.isOpen()) {
      current.marker.togglePopup();
    }
  };
}

// The path source/layer can only be created once the map style has loaded.
// On the very first page load the /state bootstrap often runs BEFORE that, so
// creation is retried on every message (seeded with the accumulated path) and
// once more on the map's load event.
function ensurePathLayer(uasid: string): void {
  const target = uasPaths[uasid];
  if (!target || map.getSource(pathSourceId(uasid))) {
    return;
  }
  try {
    map.addSource(pathSourceId(uasid), { type: "geojson", data: pathGeoJSON(target.path) });
    map.addLayer({
      id: pathLayerId(uasid),
      type: "line",
      source: pathSourceId(uasid),
      paint: { "line-color": "#007bff", "line-width": 2 },
    });
  } catch {
    // style not done loading yet - a later message or the map's load event
    // will retry
  }
}

map.on("load", () => {
  for (const uasid of Object.keys(uasPaths)) {
    ensurePathLayer(uasid);
  }
});

// The operator (pilot) of a drone, shown while the drone's popup is open
function showOperatorMarker(uasid: string): void {
  const target = uasPaths[uasid];
  if (!target?.operator || target.operatorMarker) {
    return;
  }
  const icon = markerElement("🎮", 30, 16, "#ffd54f"); // operator = amber
  icon.style.cursor = "";
  icon.title = `Operator of ${uasid}`;
  target.operatorMarker = new Marker({ element: icon })
    .setLngLat([target.operator[1], target.operator[0]])
    .addTo(map);
}

function hideOperatorMarker(uasid: string): void {
  const target = uasPaths[uasid];
  if (target) {
    target.operatorMarker?.remove();
    target.operatorMarker = null;
  }
}

// Close every open marker popup except the given one
function closeAllPopups(except: Popup): void {
  const markers: [Marker | null, Popup | null][] = [
    ...Object.values(uasPaths).map((t): [Marker, Popup] => [t.marker, t.popup]),
    ...Object.values(receivers).map((r): [Marker | null, Popup | null] => [r.marker, r.popup]),
  ];
  for (const [marker, popup] of markers) {
    if (marker && popup && popup !== except && popup.isOpen()) {
      marker.togglePopup();
    }
  }
}

// Turn both autocenter modes off - used when the user focuses a drone/plane
// so the map does not fly away from it
function disableAutocenter(): void {
  centerAutomatically = false;
  centerOnSensor = false;
  ui.autocenter.checked = false;
  ui.autocenterSensor.checked = false;
}

function processHeartbeat(heartbeat: Heartbeat, receivedAt = Date.now()): void {
  const sn = heartbeat.sn;
  if (!sn) {
    console.warn("Heartbeat data received without SN:", heartbeat);
    return;
  }

  const receiver = receivers[sn] ?? (receivers[sn] = { data: heartbeat, lastSeen: receivedAt, marker: null, popup: null });
  receiver.data = heartbeat;
  receiver.lastSeen = receivedAt;

  ui.activeReceivers.innerHTML = `Active: ${Object.keys(receivers).length}`;

  updateReceiverList();
  refreshStaleness();

  // AutoCenter on Sensor follows the LATEST active sensor - the one this
  // heartbeat came from: center it when first seen or whenever it is out of
  // the current view
  if (centerOnSensor && receiver.marker) {
    const lngLat = receiver.marker.getLngLat();
    if (!receiver.centered || !map.getBounds().contains(lngLat)) {
      fitToSensor(lngLat.toArray());
      receiver.centered = true;
    }
  }
}

function applyStaleness(marker: Marker, lastSeen: number, freshBackground: string): void {
  const markerElement = marker.getElement();
  const stale = Date.now() - (lastSeen || 0) > STALE_AFTER_MS;
  markerElement.style.backgroundColor = stale ? "#9e9e9e" : freshBackground;
  markerElement.style.filter = stale ? "grayscale(1) opacity(0.75)" : "";
}

// Markers with no fresh data for 2 minutes turn gray
function refreshStaleness(): void {
  for (const target of Object.values(uasPaths)) {
    applyStaleness(target.marker, target.lastSeen, "white");
  }
  for (const receiver of Object.values(receivers)) {
    if (receiver.marker) {
      applyStaleness(receiver.marker, receiver.lastSeen, "green");
    }
  }
}

setInterval(refreshStaleness, 10_000);

// Center the map on a point with radiusKm of space on each side
function fitKmAround([lon, lat]: LngLat, radiusKm: number): void {
  const dLat = radiusKm / 110.574; // km in degrees of latitude
  const dLon = radiusKm / (111.32 * Math.cos((lat * Math.PI) / 180)); // km in degrees of longitude
  map.fitBounds([[lon - dLon, lat - dLat], [lon + dLon, lat + dLat]], { padding: 20 });
}

// Center the map on a sensor with at least 20 km of space on each side
function fitToSensor(lngLat: LngLat): void {
  fitKmAround(lngLat, 20);
}

function updateReceiverList(): void {
  ui.receiverList.innerHTML = "";

  for (const [sn, receiver] of Object.entries(receivers)) {
    const listItem = document.createElement("li");
    listItem.id = `receiver-${sn}`;
    ui.receiverList.appendChild(listItem);

    // gnss_position is (lat, lon); the map wants (lon, lat)
    const gnss = receiver.data.gnss_position;
    const position: LngLat | null = gnss ? [gnss[1], gnss[0]] : null;
    const formattedPosition = position ? `${position[1].toFixed(5)}, ${position[0].toFixed(5)}` : "N/A";
    const positionHtml = position ? positionLink(position[1], position[0]) : "N/A";

    if (position) {
      if (!receiver.marker) {
        receiver.popup = new Popup();
        receiver.marker = new Marker({ element: markerElement("📡", 36, 20, "green") })
          .setLngLat(position)
          .addTo(map)
          .setPopup(receiver.popup);
      }
      receiver.marker.setLngLat(position);
      receiver.popup?.setHTML(`<b>SN: ${escapeHtml(sn)}</b><br><strong>Position:</strong> ${positionHtml}`);
    }

    const timestamp = new Date((receiver.data.timestamp ?? 0) * 1000).toLocaleString();
    listItem.innerHTML = `
      <strong>SN: ${escapeHtml(sn)}</strong><br>
      GNSS Position: ${positionHtml}<br>
      GNSS Satellites: ${escapeHtml(receiver.data.gnss_satellites)}<br>
      Active Receivers: ${escapeHtml(receiver.data.receivers)}<br>
      Timestamp: ${timestamp}
    `;
    // title is plain text, no escaping needed
    listItem.title = [
      `SN: ${sn}`,
      `GNSS Position: ${formattedPosition}`,
      `Satellites: ${String(receiver.data.gnss_satellites)}`,
      `Active Receivers: ${String(receiver.data.receivers)}`,
      `Timestamp: ${timestamp}`,
    ].join("\n");

    listItem.onclick = (event) => {
      if (position && !isLinkClick(event)) {
        flyToLinear(position, 0.5, focusZoom());
      }
    };
  }
}

function onAutocenterSensorChange(): void {
  centerOnSensor = ui.autocenterSensor.checked;
  if (!centerOnSensor) {
    return;
  }
  // Re-center on the latest active sensor (freshest heartbeat)
  const latest = Object.values(receivers)
    .filter((receiver) => receiver.marker)
    .sort((a, b) => (b.lastSeen || 0) - (a.lastSeen || 0))[0];
  if (latest?.marker) {
    fitToSensor(latest.marker.getLngLat().toArray());
  }
}

// Zoom to the country the browser is likely in; on any failure the default
// view stays. A sensor position arriving first wins - it is more specific.
async function zoomToLocaleCountry(): Promise<void> {
  try {
    const bounds = await localeCountryBounds();
    if (bounds && !Object.values(receivers).some((receiver) => receiver.marker)) {
      map.fitBounds(bounds, { padding: 20 });
    }
  } catch (e) {
    console.warn("Could not zoom to the locale country:", e);
  }
}

ui.connectButton.addEventListener("click", connect);
ui.autocenter.checked = centerAutomatically;
ui.autocenter.addEventListener("click", () => {
  centerAutomatically = ui.autocenter.checked;
});
ui.autocenterSensor.checked = centerOnSensor;
ui.autocenterSensor.addEventListener("click", onAutocenterSensorChange);
ui.connectionUrl.placeholder = `${window.location.origin}${BASE_PATH}`;
void zoomToLocaleCountry();
connect();

// For the browser tests and for debugging from the console
declare global {
  interface Window {
    scoutMap: {
      map: MapLibreMap;
      readonly uasPaths: Record<string, Target>;
      readonly receivers: Record<string, Receiver>;
      pathSourceId: (uasid: string) => string;
    };
  }
}

window.scoutMap = {
  map,
  get uasPaths() {
    return uasPaths;
  },
  get receivers() {
    return receivers;
  },
  pathSourceId,
};
