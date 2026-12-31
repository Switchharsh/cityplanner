#!/usr/bin/env node
// Render the 1200x630 share image (og:image) from exported data files.
//
//   node scripts/share-image.mjs [--data public/data/munich] [--out public/share.png]
//
// Uses Playwright's Chromium (npx playwright install chromium) and a plain 2D canvas, so it
// needs no build and no network. Draws water, main roads, the S-Bahn, the real U-Bahn (warm
// white, dashed) and the champion (line colours), plus the headline text from summary.json.

import { readFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "@playwright/test";

const here = dirname(new URL(import.meta.url).pathname);
const { values } = parseArgs({
  options: {
    data: { type: "string", default: resolve(here, "../public/data/munich") },
    out: { type: "string", default: resolve(here, "../public/share.png") },
  },
});

const read = (f) => JSON.parse(readFileSync(resolve(values.data, f), "utf8"));
const summary = read("summary.json");
const networks = read("networks.json");
const city = read("city.geojson");
const sample = [summary, networks, city].some((f) => f.sample === true);

const payload = {
  headline: summary.headline?.text?.trim() || "Results for this run are not available yet.",
  sample,
  bbox: city.bbox,
  city: city.features,
  sbahn: networks.sbahn.lines.map((l) => l.paths),
  real: networks.networks.real.lines.map((l) => l.paths),
  champion: networks.networks.champion.lines.map((l) => ({ index: l.index, paths: l.paths })),
  champStations: networks.networks.champion.stations.map((s) => [s.lon, s.lat, s.lines[0] ?? 0]),
};

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:#05070f}
canvas{display:block}
</style></head><body><canvas id="c" width="1200" height="630"></canvas></body></html>`;

function draw(p) {
  const COLOURS = ["#ff5a5f", "#2ec5ff", "#ffd23f", "#3ddc84", "#b47cff", "#ff9f1c", "#4d7cff", "#ff5ad1"];
  const c = document.getElementById("c");
  const g = c.getContext("2d");
  g.fillStyle = "#05070f";
  g.fillRect(0, 0, 1200, 630);

  // Map area: right 700 px, Web Mercator fitted to the networks.
  const box = { x: 470, y: 15, w: 715, h: 600 };
  const merc = ([lon, lat]) => [lon, Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * (180 / Math.PI)];
  const pts = [...p.real.flat(2), ...p.champion.flatMap((l) => l.paths).flat()];
  const ms = pts.map(merc);
  let [x0, x1] = [Math.min(...ms.map((m) => m[0])), Math.max(...ms.map((m) => m[0]))];
  let [y0, y1] = [Math.min(...ms.map((m) => m[1])), Math.max(...ms.map((m) => m[1]))];
  const padX = (x1 - x0) * 0.12, padY = (y1 - y0) * 0.12;
  x0 -= padX; x1 += padX; y0 -= padY; y1 += padY;
  const k = Math.min(box.w / (x1 - x0), box.h / (y1 - y0));
  const ox = box.x + (box.w - (x1 - x0) * k) / 2, oy = box.y + (box.h - (y1 - y0) * k) / 2;
  const P = (ll) => { const [mx, my] = merc(ll); return [ox + (mx - x0) * k, oy + (y1 - my) * k]; };

  g.save();
  g.beginPath(); g.rect(box.x - 20, 0, 1200 - box.x + 20, 630); g.clip();
  const path = (line) => { line.forEach((pt, i) => { const [x, y] = P(pt); i ? g.lineTo(x, y) : g.moveTo(x, y); }); };
  for (const f of p.city) {
    const t = f.geometry.type, co = f.geometry.coordinates;
    g.beginPath();
    if (t === "Polygon") co.forEach(path);
    else if (t === "MultiPolygon") co.forEach((poly) => poly.forEach(path));
    else if (t === "LineString") path(co);
    else if (t === "MultiLineString") co.forEach(path);
    if (f.properties.layer === "water") { g.fillStyle = "#0c1730"; g.fill("evenodd"); }
    else if (f.properties.layer === "park") { g.fillStyle = "#0a1420"; g.fill("evenodd"); }
    else { g.strokeStyle = "#1e2740"; g.lineWidth = 1; g.stroke(); }
  }
  const stroke = (paths, colour, width, glow, dash) => {
    g.setLineDash(dash || []);
    g.lineCap = "round"; g.lineJoin = "round";
    g.beginPath(); paths.forEach(path);
    if (glow) { g.save(); g.shadowColor = colour; g.shadowBlur = glow; g.strokeStyle = colour; g.globalAlpha = 0.55; g.lineWidth = width * 2.2; g.stroke(); g.restore(); }
    g.strokeStyle = colour; g.lineWidth = width; g.stroke();
    g.setLineDash([]);
  };
  for (const l of p.sbahn) stroke(l, "#5b6a8c", 1.6, 0);
  for (const l of p.real) stroke(l, "#ffe8c2", 3, 8, [10, 7]);
  for (const l of p.champion) stroke(l.paths, COLOURS[l.index % 8], 4.5, 16);
  for (const [lon, lat, i] of p.champStations) {
    const [x, y] = P([lon, lat]);
    g.beginPath(); g.arc(x, y, 4.5, 0, Math.PI * 2);
    g.fillStyle = "#05070f"; g.fill(); g.lineWidth = 2; g.strokeStyle = COLOURS[i % 8]; g.stroke();
  }
  g.restore();

  // Text column.
  const font = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
  g.fillStyle = "#a6b0c6"; g.font = `700 22px ${font}`;
  g.fillText("METRO EVOLVER", 56, 92);
  g.fillStyle = "#e9edf5"; g.font = `650 40px ${font}`;
  const words = p.headline.split(/\s+/);
  let line = "", y = 160;
  const lines = [];
  for (const w of words) {
    const t = line ? `${line} ${w}` : w;
    if (g.measureText(t).width > 390 && line) { lines.push(line); line = w; } else line = t;
  }
  if (line) lines.push(line);
  for (const l of lines.slice(0, 7)) { g.fillText(l, 56, y); y += 50; }
  g.font = `400 20px ${font}`; g.fillStyle = "#a6b0c6";
  const legendY = 520;
  g.setLineDash([10, 7]); g.strokeStyle = "#ffe8c2"; g.lineWidth = 3;
  g.beginPath(); g.moveTo(56, legendY - 7); g.lineTo(96, legendY - 7); g.stroke(); g.setLineDash([]);
  g.fillText("Real U-Bahn", 108, legendY);
  COLOURS.slice(0, 4).forEach((col, i) => { g.strokeStyle = col; g.lineWidth = 4; g.beginPath(); g.moveTo(56 + i * 10, legendY + 28); g.lineTo(66 + i * 10, legendY + 28); g.stroke(); });
  g.fillText("Evolved lines", 108, legendY + 35);
  g.fillStyle = "#e9edf5"; g.font = `600 18px ${font}`;
  g.fillText("An experiment, not planning advice.", 56, 600);
  g.fillStyle = "#a6b0c6"; g.font = `400 14px ${font}`;
  g.fillText("Map data © OpenStreetMap contributors", 900, 618);
  if (p.sample) {
    g.fillStyle = "#3a2a05"; g.fillRect(56, 30, 260, 34);
    g.fillStyle = "#ffe7a3"; g.font = `700 18px ${font}`; g.fillText("SAMPLE DATA, NOT RESULTS", 66, 54);
  }
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
  await page.setContent(html);
  await page.evaluate(draw, payload);
  mkdirSync(dirname(resolve(values.out)), { recursive: true });
  await page.locator("#c").screenshot({ path: resolve(values.out) });
  console.log(`share image written to ${resolve(values.out)}${sample ? " (sample data)" : ""}`);
} finally {
  await browser.close();
}
