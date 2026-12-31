// Pure GeoJSON builders for the map sources (kept apart from MapLibre so they can be unit tested).

import { lineColour } from "./colors";
import type { DrawNetwork } from "./timeline";
import type { Networks, Traffic } from "./types";

type Props = Record<string, string | number | boolean>;

export interface Feature {
  type: "Feature";
  id?: number;
  properties: Props;
  geometry:
    | { type: "LineString"; coordinates: [number, number][] }
    | { type: "MultiLineString"; coordinates: [number, number][][] }
    | { type: "Point"; coordinates: [number, number] };
}

export interface FC {
  type: "FeatureCollection";
  features: Feature[];
}

export const EMPTY: FC = { type: "FeatureCollection", features: [] };

export function linesFC(net: DrawNetwork): FC {
  return {
    type: "FeatureCollection",
    features: net.lines.map((l) => ({
      type: "Feature",
      properties: { index: l.index, name: l.name, colour: lineColour(l.index) },
      geometry: { type: "MultiLineString", coordinates: l.paths },
    })),
  };
}

export function stationsFC(net: DrawNetwork): FC {
  return {
    type: "FeatureCollection",
    features: net.stations.map((s) => ({
      type: "Feature",
      properties: {
        key: s.key,
        colour: lineColour(s.lineIdx[0] ?? 0),
        transfer: s.lineIdx.length > 1,
      },
      geometry: { type: "Point", coordinates: [s.lon, s.lat] },
    })),
  };
}

export function sbahnLinesFC(n: Networks): FC {
  return {
    type: "FeatureCollection",
    features: n.sbahn.lines.map((l) => ({
      type: "Feature",
      properties: { name: l.name },
      geometry: { type: "MultiLineString", coordinates: l.paths },
    })),
  };
}

export function sbahnStationsFC(n: Networks): FC {
  return {
    type: "FeatureCollection",
    features: n.sbahn.stations.map((s, i) => ({
      type: "Feature",
      properties: { key: `s-${i}` },
      geometry: { type: "Point", coordinates: [s.lon, s.lat] },
    })),
  };
}

/** Road load for one network; null when the file has no link flows for it. */
export function trafficFC(t: Traffic, key: "baseline" | "real" | "champion"): FC | null {
  const load = t.networks[key];
  if (!load) return null;
  return {
    type: "FeatureCollection",
    features: t.roads.map((r, i) => ({
      type: "Feature",
      properties: { vc: load.vc[i] ?? 0, congested: (load.vc[i] ?? 0) > t.congested_above },
      geometry: { type: "LineString", coordinates: r.path },
    })),
  };
}
