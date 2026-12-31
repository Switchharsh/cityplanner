// Night-city palette. Transit lines are the only saturated colour on the map.

export const LAND = "#05070f";
export const WATER = "#0c1730";
export const PARK = "#0a1420";
export const ROAD = "#1b2338";
export const ROAD_MAJOR = "#242e48";
export const SBAHN = "#5b6a8c";
export const REAL = "#ffe8c2"; // warm white

/** Evolved line colours by line `index` (0 to 7). */
export const LINE_COLOURS = [
  "#ff5a5f", // red
  "#2ec5ff", // cyan
  "#ffd23f", // yellow
  "#3ddc84", // green
  "#b47cff", // violet
  "#ff9f1c", // orange
  "#4d7cff", // blue
  "#ff5ad1", // magenta
] as const;

export function lineColour(index: number): string {
  return LINE_COLOURS[((index % 8) + 8) % 8];
}

/**
 * Road load colours for volume/capacity, muted so the transit lines stay the brightest
 * thing on the map. Congested roads (v/c above 1) are also drawn wider, so colour is
 * not the only cue.
 */
export const TRAFFIC_STOPS: [number, string][] = [
  [0, "#1c2640"],
  [0.6, "#4a4766"],
  [1, "#b07a8c"],
];
export const TRAFFIC_CONGESTED = "#e2a3b4";
