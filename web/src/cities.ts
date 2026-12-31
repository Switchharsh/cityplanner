// City choice (task 18): which city the address asks for, and the address for a city.
// The city is in the query string (?city=berlin) so a view can be shared and Back works.

import type { CityEntry, CityIndex } from "./types";

export const CITY_PARAM = "city";

export type CityChoice = { ok: true; city: CityEntry } | { ok: false; requested: string };

/** The city named in a query string, or null when it names none. */
export function requestedCity(search: string): string | null {
  const v = new URLSearchParams(search).get(CITY_PARAM)?.trim().toLowerCase();
  return v ? v : null;
}

/** The index entry for the requested city; the index default when none is requested. */
export function chooseCity(index: CityIndex, requested: string | null): CityChoice {
  const id = requested ?? index.default;
  const city = index.cities.find((c) => c.id === id);
  return city ? { ok: true, city } : { ok: false, requested: id };
}

/** The same address with ?city=<id>, keeping the path, other parameters and the hash. */
export function cityHref(href: string, id: string): string {
  const u = new URL(href);
  u.searchParams.set(CITY_PARAM, id);
  return `${u.pathname}${u.search}${u.hash}`;
}

/** Display names, for the message about a city that has no data. */
export function cityList(index: CityIndex): string {
  const names = index.cities.map((c) => c.name);
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}
