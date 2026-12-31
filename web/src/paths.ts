// Where the site lives. The same build runs at a root path (Cloudflare Pages, "/") or under a
// sub-path (GitHub Pages, "/cityplanner/"). The build sets the base from BASE_PATH
// (vite.config.ts); at runtime it is import.meta.env.BASE_URL, and every data file and page
// link is built from it, never from an absolute "/data/...".

/** A base path with one leading and one trailing slash; empty or unset means "/". */
export function normalizeBase(raw: string | undefined): string {
  const parts = (raw ?? "").trim().split("/").filter(Boolean);
  return parts.length ? `/${parts.join("/")}/` : "/";
}

/** A file or page below the site base, e.g. siteUrl("/cityplanner/", "method.html"). */
export function siteUrl(base: string, path = ""): string {
  const b = base.endsWith("/") ? base : `${base}/`;
  return `${b}${path.replace(/^\/+/, "")}`;
}

/** The folder holding cities.json and the per-city data folders. */
export function dataRoot(base: string): string {
  return siteUrl(base, "data");
}
