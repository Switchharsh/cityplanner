// Timeline helpers: thinning, frame lookup and turning a frame into a drawable network.

import type { Frame, Networks, Timeline } from "./types";

export const MAX_FRAMES = 60;

/**
 * Evenly pick at most `max` items, always keeping the first and the last.
 * The exporter already thins to 60 frames; this guards the slider against larger files.
 */
export function thinEven<T>(items: readonly T[], max: number = MAX_FRAMES): T[] {
  if (max < 1) return [];
  if (items.length <= max) return items.slice();
  if (max === 1) return [items[items.length - 1]];
  const out: T[] = [];
  const step = (items.length - 1) / (max - 1);
  let last = -1;
  for (let i = 0; i < max; i++) {
    const idx = Math.round(i * step);
    if (idx !== last) out.push(items[idx]);
    last = idx;
  }
  return out;
}

/** Frames in generation order, thinned to at most MAX_FRAMES. */
export function sortedFrames(t: Timeline): Frame[] {
  return thinEven(
    t.frames.slice().sort((a, b) => a.generation - b.generation),
    MAX_FRAMES,
  );
}

/**
 * Index of the champion that was current at `generation`: the last frame whose
 * generation is not after it. Before the first frame, the first frame.
 */
export function frameIndexAt(frames: readonly Frame[], generation: number): number {
  if (frames.length === 0) return -1;
  let lo = 0;
  let hi = frames.length - 1;
  if (generation < frames[0].generation) return 0;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (frames[mid].generation <= generation) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

export interface DrawLine {
  index: number;
  name: string;
  paths: [number, number][][];
}

export interface DrawStation {
  key: string;
  name: string | null;
  id: number | string;
  lon: number;
  lat: number;
  /** colour indices of the evolved/real lines serving it */
  lineIdx: number[];
  lineNames: string[];
  population: number;
}

export interface DrawNetwork {
  lines: DrawLine[];
  stations: DrawStation[];
}

function evolvedLineName(i: number): string {
  return `Line ${i + 1}`;
}

/** A timeline frame as a network: straight track between stops, stations from `stops`. */
export function frameNetwork(t: Timeline, frame: Frame): DrawNetwork {
  const byId = new Map<string, DrawStation>();
  const lines: DrawLine[] = [];
  frame.lines.forEach((stopIds, i) => {
    const pts: [number, number][] = [];
    for (const id of stopIds) {
      const s = t.stops[String(id)];
      if (!s) continue;
      pts.push([s[0], s[1]]);
      let st = byId.get(String(id));
      if (!st) {
        st = { key: `e-${id}`, name: null, id, lon: s[0], lat: s[1], lineIdx: [], lineNames: [], population: s[2] };
        byId.set(String(id), st);
      }
      if (!st.lineIdx.includes(i)) {
        st.lineIdx.push(i);
        st.lineNames.push(evolvedLineName(i));
      }
    }
    if (pts.length >= 2) lines.push({ index: i, name: evolvedLineName(i), paths: [pts] });
  });
  return { lines, stations: [...byId.values()] };
}

/** A network from networks.json (real or champion) in the same drawable form. */
export function fileNetwork(n: Networks, key: "real" | "champion"): DrawNetwork {
  const net = n.networks[key];
  const names = new Map(net.lines.map((l) => [l.index, l.name]));
  const prefix = key === "real" ? "r" : "e";
  return {
    lines: net.lines.map((l) => ({ index: l.index, name: l.name, paths: l.paths })),
    stations: net.stations.map((s) => ({
      key: `${prefix}-${s.id}`,
      name: s.name,
      id: s.id,
      lon: s.lon,
      lat: s.lat,
      lineIdx: s.lines.slice(),
      lineNames: s.lines.map((i) => names.get(i) ?? `Line ${i + 1}`),
      population: s.population_750m,
    })),
  };
}

/**
 * The evolved network to draw for a frame. The final champion from networks.json has
 * full-evaluation data and track paths, so it is used when the frame is that champion.
 */
export function evolvedAt(n: Networks, t: Timeline, frame: Frame): DrawNetwork {
  if (n.networks.champion.generation === frame.generation) return fileNetwork(n, "champion");
  return frameNetwork(t, frame);
}
