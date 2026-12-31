import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// Fixture layout mirrors web/public/data: cities.json, munich/ (smoke export), berlin/ and
// hamburg/ (hand-made pilot fixtures, sample: true).
const DIR = resolve(import.meta.dirname, "../fixtures/data");

/** A fixture file; a bare file name means Munich's ("summary.json" = "munich/summary.json"). */
function fixturePath(file: string): string {
  return resolve(DIR, file.includes("/") || file === "cities.json" ? file : `munich/${file}`);
}

export function fixtureText(file: string): string {
  return readFileSync(fixturePath(file), "utf8");
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function fixture(file: string): any {
  return JSON.parse(fixtureText(file));
}

/**
 * A fetch stand-in that serves the fixture folder for URLs under /data/, with optional
 * overrides per file name or per path below /data/ (e.g. "berlin/summary.json").
 */
export function fixtureFetch(overrides: Record<string, string | number> = {}) {
  const calls: string[] = [];
  const fn = async (url: string): Promise<Response> => {
    calls.push(url);
    const rel = url.replace(/^.*\/data\//, "");
    const o = overrides[rel] ?? overrides[rel.split("/").pop()!];
    if (typeof o === "number") return new Response("nope", { status: o });
    if (typeof o === "string") return new Response(o, { status: 200 });
    try {
      return new Response(fixtureText(rel), { status: 200 });
    } catch {
      return new Response("not found", { status: 404 });
    }
  };
  return { fn, calls };
}
