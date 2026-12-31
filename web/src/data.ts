// The one place that knows where the data files live. `${root}/cities.json` lists the
// cities; each city's files are read from `${root}/<city path>/<file>` at runtime, and only
// for the city the visitor chose (task 18). The root comes from dataRoot() in paths.ts, so it
// follows the site's base path.

import { ShapeError, checkCities, checkCity, checkNetworks, checkSummary, checkTimeline, checkTraffic } from "./validate";
import type { CityEntry, CityIndex, FirstView, Networks, Summary, Traffic } from "./types";

export const CITY_INDEX = "cities.json";

export const FIRST_VIEW_FILES = ["summary.json", "networks.json", "timeline.json", "city.geojson"] as const;

export class DataError extends Error {
  constructor(
    readonly file: string,
    readonly reason: string,
  ) {
    super(`${file}: ${reason}`);
    this.name = "DataError";
  }
}

type Fetch = (url: string) => Promise<Response>;

function joinUrl(base: string, file: string): string {
  return `${base.replace(/\/+$/, "")}/${file}`;
}

async function fetchJson<T>(fetchFn: Fetch, base: string, file: string, check: (v: unknown) => T): Promise<T> {
  let res: Response;
  try {
    res = await fetchFn(joinUrl(base, file));
  } catch {
    throw new DataError(file, "could not be downloaded (network error)");
  }
  if (!res.ok) throw new DataError(file, `could not be downloaded (HTTP ${res.status})`);
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new DataError(file, "is not valid JSON");
  }
  try {
    return check(body);
  } catch (e) {
    if (e instanceof ShapeError) throw new DataError(file, `has an unexpected shape: ${e.where} ${e.problem}`.trim());
    throw e;
  }
}

export interface DataSource {
  readonly base: string;
  loadFirstView(): Promise<FirstView>;
  loadSummary(): Promise<Summary>;
  loadNetworks(): Promise<Networks>;
  loadTraffic(): Promise<Traffic>;
}

export function createDataSource(base: string, fetchFn: Fetch = (u) => fetch(u)): DataSource {
  let traffic: Promise<Traffic> | null = null;
  return {
    base,
    async loadFirstView() {
      const [summary, networks, timeline, city] = await Promise.all([
        fetchJson(fetchFn, base, "summary.json", checkSummary),
        fetchJson(fetchFn, base, "networks.json", checkNetworks),
        fetchJson(fetchFn, base, "timeline.json", checkTimeline),
        fetchJson(fetchFn, base, "city.geojson", checkCity),
      ]);
      return { summary, networks, timeline, city };
    },
    loadSummary: () => fetchJson(fetchFn, base, "summary.json", checkSummary),
    loadNetworks: () => fetchJson(fetchFn, base, "networks.json", checkNetworks),
    loadTraffic() {
      // Loaded on demand (not in the first view) and cached; a failure can be retried.
      traffic ??= fetchJson(fetchFn, base, "traffic.json", checkTraffic).catch((e: unknown) => {
        traffic = null;
        throw e;
      });
      return traffic;
    },
  };
}

/** The city index, `${root}/cities.json`. */
export function loadCityIndex(root: string, fetchFn: Fetch = (u) => fetch(u)): Promise<CityIndex> {
  return fetchJson(fetchFn, root, CITY_INDEX, checkCities);
}

/** Base URL of one city's files. */
export function cityBase(root: string, city: Pick<CityEntry, "path">): string {
  return joinUrl(root, city.path);
}

/** True if any loaded file says it is hand-made sample data. */
export function isSample(...files: ({ sample: boolean } | null | undefined)[]): boolean {
  return files.some((f) => f?.sample === true);
}
