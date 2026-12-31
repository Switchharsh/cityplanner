import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const DIR = resolve(import.meta.dirname, "../fixtures/data");

export function fixtureText(file: string): string {
  return readFileSync(resolve(DIR, file), "utf8");
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function fixture(file: string): any {
  return JSON.parse(fixtureText(file));
}

/** A fetch stand-in that serves the fixture folder, with optional overrides per file. */
export function fixtureFetch(overrides: Record<string, string | number> = {}) {
  const calls: string[] = [];
  const fn = async (url: string): Promise<Response> => {
    calls.push(url);
    const file = url.split("/").pop()!;
    const o = overrides[file];
    if (typeof o === "number") return new Response("nope", { status: o });
    if (typeof o === "string") return new Response(o, { status: 200 });
    try {
      return new Response(fixtureText(file), { status: 200 });
    } catch {
      return new Response("not found", { status: 404 });
    }
  };
  return { fn, calls };
}
