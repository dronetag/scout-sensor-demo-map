// A good opening view: the country the browser is likely in.

interface NominatimPlace {
  address?: { country_code?: string };
  /** [south, north, west, east] */
  boundingbox?: [string, string, string, string];
}

async function nominatim(query: string): Promise<NominatimPlace | undefined> {
  const resp = await fetch(`https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&${query}`);
  return ((await resp.json()) as NominatimPlace[])[0];
}

/**
 * The bounds ([[west, south], [east, north]]) of the country the browser is
 * likely in, or undefined when unknown. The timezone ("Europe/Prague")
 * pinpoints the country even when the browser UI language is foreign
 * (en-US); the locale region is the fallback. Nominatim resolves the country
 * outline.
 */
export async function localeCountryBounds(): Promise<[[number, number], [number, number]] | undefined> {
  let country = "";
  const timezoneCity = (Intl.DateTimeFormat().resolvedOptions().timeZone || "")
    .split("/").pop()?.replace(/_/g, " ");
  if (timezoneCity) {
    const place = await nominatim(`city=${encodeURIComponent(timezoneCity)}&addressdetails=1`);
    country = place?.address?.country_code || "";
  }
  if (!country) {
    country = new Intl.Locale(navigator.language).maximize().region || "";
  }
  if (!country) {
    return undefined;
  }
  const box = (await nominatim(`country=${encodeURIComponent(country)}`))?.boundingbox;
  if (!box) {
    return undefined;
  }
  return [[+box[2], +box[0]], [+box[3], +box[1]]];
}
