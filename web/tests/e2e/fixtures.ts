import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Page } from "@playwright/test";

export const FIXTURE_DIR = resolve(import.meta.dirname, "../fixtures/data");

export type Json = Record<string, unknown>;

export function fixture(file: string): Json {
  return JSON.parse(readFileSync(resolve(FIXTURE_DIR, file), "utf8")) as Json;
}

export interface Options {
  /** Change a file's JSON before it is served. */
  edit?: Partial<Record<string, (j: Json) => void>>;
  /** Files to answer with HTTP 404. */
  missing?: string[];
}

/**
 * Serve the smoke-export fixture for every /data/* request, so the tests never depend on
 * what is in web/public/data. Also records every request the page makes.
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
  await page.route("**/data/*", async (route) => {
    const file = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    if (opts.missing?.includes(file)) return route.fulfill({ status: 404, body: "not found" });
    let text: string;
    try {
      text = readFileSync(resolve(FIXTURE_DIR, file), "utf8");
    } catch {
      return route.fulfill({ status: 404, body: "not found" });
    }
    const edit = opts.edit?.[file];
    if (edit) {
      const j = JSON.parse(text) as Json;
      edit(j);
      text = JSON.stringify(j);
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: text });
  });
  return { requests, bytes };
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
