// Turning message fields into text and HTML.

// Technologies that mark a target as aviation (aircraft) instead of a drone
const AVIATION_TECHS = ["AB", "AL", "OG", "UT"];

export function isAviationTech(tech: unknown): boolean {
  return typeof tech === "string" && AVIATION_TECHS.includes(tech);
}

// ASTM F3411 UA types (+ the extended aviation-only value 16 = Jet)
const UA_TYPES: Record<number, string> = {
  0: "Undeclared", 1: "Aeroplane", 2: "Helicopter / Multirotor", 3: "Gyroplane",
  4: "Hybrid Lift", 5: "Ornithopter", 6: "Glider", 7: "Kite",
  8: "Free Balloon", 9: "Captive Balloon", 10: "Airship", 11: "Parachute",
  12: "Rocket", 13: "Tethered Powered Aircraft", 14: "Ground Obstacle", 15: "Other",
  16: "Jet",
};

export function categoryLabel(uaType: unknown, isAviation: boolean): string {
  if (uaType === 2) {
    return isAviation ? "Helicopter" : "Multirotor";
  }
  // hasOwn: a crafted UA type such as "constructor" is just an unknown one
  if ((typeof uaType === "number" || typeof uaType === "string") && Object.hasOwn(UA_TYPES, uaType)) {
    return UA_TYPES[uaType as number] as string;
  }
  return `Unknown (${String(uaType)})`;
}

export function markerIcon(uaType: unknown, isAviation: boolean): string {
  if (isAviation) {
    return uaType === 2 ? "🚁" : "✈️";
  }
  return "🛸";
}

const HTML_ESCAPES: Record<string, string> = {
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
};

// Every field of a message comes from the radio or the network and may be
// crafted - escape it before it goes into HTML
export function escapeHtml(value: unknown): string {
  return String(value).replace(/[&<>"']/g, (c) => HTML_ESCAPES[c] ?? c);
}

// Coordinates as a clickable Google Maps link. Number(): never let a crafted
// value into the href.
export function positionLink(lat: unknown, lon: unknown): string {
  const latitude = Number(lat);
  const longitude = Number(lon);
  const text = `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`;
  return `<a href="https://maps.google.com/?q=${latitude},${longitude}" target="_blank" rel="noopener">${text}</a>`;
}

// ODID timestamps are UTC but arrive as naive ISO strings (no "Z"); without
// marking them as UTC the browser would read them as local time and display
// the UTC clock value unconverted
export function parseUtcTimestamp(value: unknown): Date {
  if (typeof value === "string" && !/(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(value)) {
    return new Date(value + "Z");
  }
  return new Date(value as string | number);
}
