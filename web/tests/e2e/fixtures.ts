import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Page } from "@playwright/test";
import { normalizeBase } from "../../src/paths";

export const FIXTURE_DIR = resolve(import.meta.dirname, "../fixtures/data");

/** The site's base path in this run ("/" or e.g. "/cityplanner/"), set by playwright.config.ts. */
export const BASE = normalizeBase(process.env.BASE_PATH);
const DATA_PREFIX = `${BASE}data/`;

export type Json = Record<string, unknown>;

/** A fixture file; a bare file name means Munich's. */
export function fixture(file: string): Json {
  const rel = file.includes("/") || file === "cities.json" ? file : `munich/${file}`;
  return JSON.parse(readFileSync(resolve(FIXTURE_DIR, rel), "utf8")) as Json;
}

export interface Options {
  /** Change a file's JSON before it is served. Key: "berlin/summary.json", or a bare file name for every city. */
  edit?: Partial<Record<string, (j: Json) => void>>;
  /** Files to answer with HTTP 404, keyed like `edit`. */
  missing?: string[];
}

/**
 * Serve the fixture folder (cities.json, munich/ smoke export, berlin/ and hamburg/ pilot
 * samples) for every request below `${BASE}data/`; data asked for outside the base path is
 * not served, so a wrong absolute URL fails the test, so the tests never depend on what is in
 * web/public/data. Also records every request the page makes.
 */
export async function serveData(page: Page, opts: Options = {}): Promise<{ requests: string[]; bytes: Map<string, number> }> {
  const requests: string[] = [];
  const bytes = new Map<string, number>();
  page.on("request", (r) => requests.push(r.url()));
  page.on("response", async (r) => {
    try {
      const b = await r.body();
      bytes.set(r.url(), b.length);
    } catch {
      /* redirects and aborted requests have no body */
    }
  });
  await page.route((url) => url.pathname.startsWith(DATA_PREFIX), async (route) => {
    const rel = new URL(route.request().url()).pathname.slice(DATA_PREFIX.length);
    const file = rel.split("/").pop() ?? "";
    if (rel.includes("..") || opts.missing?.includes(rel) || opts.missing?.includes(file)) return route.fulfill({ status: 404, body: "not found" });
    let text: string;
    try {
      text = readFileSync(resolve(FIXTURE_DIR, rel), "utf8");
    } catch {
      return route.fulfill({ status: 404, body: "not found" });
    }
    const edit = opts.edit?.[rel] ?? opts.edit?.[file];
    if (edit) {
      const j = JSON.parse(text) as Json;
      edit(j);
      text = JSON.stringify(j);
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: text });
  });
  return { requests, bytes };
}

/**
 * Data files requested so far, as paths below `${BASE}data/` (e.g. "berlin/summary.json").
 * A data request outside the base path keeps its full path, so it shows up as unexpected.
 */
export function dataRequests(requests: string[]): string[] {
  return requests
    .map((u) => new URL(u).pathname)
    .filter((p) => p.includes("/data/"))
    .map((p) => (p.startsWith(DATA_PREFIX) ? p.slice(DATA_PREFIX.length) : p));
}

/** A timeline with two champions: generation 0 with fewer lines, then the fixture's frame. */
export function twoFrames(t: Json): void {
  const frames = t.frames as { generation: number; fitness_min: number; cost: number; lines: number[][] }[];
  const last = frames[frames.length - 1];
  frames.unshift({ generation: 0, fitness_min: last.fitness_min + 0.2, cost: last.cost / 2, lines: last.lines.slice(0, 1) });
}

export async function waitForMap(page: Page): Promise<void> {
  await page.locator("#map[data-ready='true']").waitFor({ state: "attached", timeout: 30_000 });
}
