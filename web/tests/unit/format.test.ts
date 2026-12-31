import { describe, expect, it } from "vitest";
import { figureRows, overlapLines, sensitivityText } from "../../src/figures";
import { costUnits, dateTime, integer, km, minutes, NOT_AVAILABLE, people, percent, signed, stationName } from "../../src/format";
import { headlineText, NO_HEADLINE, runStatus } from "../../src/headline";
import { lineColour, LINE_COLOURS } from "../../src/colors";
import { fixture } from "./helpers";

describe("format", () => {
  it("formats numbers with units", () => {
    expect(minutes(20.6622)).toBe("20.7 min");
    expect(percent(0.0447)).toBe("4.5%");
    expect(percent(0.26, 0)).toBe("26%");
    expect(km(282.56)).toBe("283 km");
    expect(costUnits(151.9109)).toBe("151.9 units");
    expect(integer(10636)).toBe("10,636");
    expect(people(3176)).toBe("3,176 residents");
    expect(signed(-0.31, " min")).toBe("−0.3 min");
    expect(signed(0.02, " min")).toBe("±0.0 min");
    expect(signed(1.25, "%", 0)).toBe("+1%");
  });

  it("shows 'not available yet' for missing values", () => {
    for (const f of [minutes, percent, km, costUnits, integer, people]) {
      expect(f(null)).toBe(NOT_AVAILABLE);
      expect(f(undefined)).toBe(NOT_AVAILABLE);
      expect(f(Number.NaN)).toBe(NOT_AVAILABLE);
    }
    expect(dateTime("not a date")).toBe(NOT_AVAILABLE);
    expect(dateTime(null)).toBe(NOT_AVAILABLE);
  });

  it("formats dates in UTC", () => {
    expect(dateTime("2026-12-31T15:56:39Z")).toBe("2026-12-31 15:56 UTC");
  });

  it("names unnamed stations", () => {
    expect(stationName(null, 2107)).toBe("Unnamed station 2107");
    expect(stationName("  ", 5)).toBe("Unnamed station 5");
    expect(stationName("Marienplatz", 1)).toBe("Marienplatz");
  });
});

describe("headline", () => {
  it("uses the file's text only", () => {
    const s = fixture("summary.json");
    expect(headlineText(s)).toBe(s.headline.text);
  });

  it("falls back without inventing a claim", () => {
    expect(headlineText({ headline: null })).toBe(NO_HEADLINE);
    expect(headlineText({ headline: { text: "  ", rediscovered: false, beat: false } })).toBe(NO_HEADLINE);
    expect(headlineText(null)).toBe(NO_HEADLINE);
    expect(NO_HEADLINE).not.toMatch(/\d/);
  });

  it("run status from the run fields", () => {
    const s = fixture("summary.json");
    expect(runStatus(s)).toBe("Still evolving: 2 generations so far.");
    s.run.finished = true;
    s.run.generation = 300;
    expect(runStatus(s)).toBe("Finished after 300 generations.");
  });
});

describe("figures", () => {
  it("has the five Req 9.4 rows for each network, from the file", () => {
    const n = fixture("networks.json");
    const rows = figureRows(n);
    expect(rows.map((r) => r.label)).toEqual(["Perceived travel time", "Average trip time", "Rail share", "Congested road length", "Cost"]);
    // Travel times have two decimals, so close networks do not read the same.
    expect(rows[0].values).toEqual(["20.66 min", "19.75 min", "20.45 min"]);
    expect(rows[1].values).toEqual(["20.88 min", "21.31 min", "20.96 min"]);
    expect(rows[2].values).toEqual(["4.5%", "9.7%", "5.6%"]);
  });

  it("null congestion or missing networks read 'not available yet'", () => {
    const n = fixture("networks.json");
    n.networks.champion.metrics.congested_road_km = null;
    expect(figureRows(n)[3].values[2]).toBe(NOT_AVAILABLE);
    expect(figureRows(null)[0].values).toEqual([NOT_AVAILABLE, NOT_AVAILABLE, NOT_AVAILABLE]);
  });

  it("overlap and sensitivity from the comparison, null when missing", () => {
    const s = fixture("summary.json");
    const lines = overlapLines(s.comparison)!;
    expect(lines[0].value).toBe("26%");
    expect(lines[0].chance).toBe("chance level 23% (5 to 95%: 3% to 46%)");
    expect(lines[0].label).toContain("750 m");
    expect(sensitivityText(s.comparison)).toContain("0% of 12 cases");
    expect(sensitivityText(s.comparison)).toContain("In this simulation");
    expect(overlapLines(null)).toBeNull();
    expect(sensitivityText(null)).toBe(NOT_AVAILABLE);
  });
});

describe("colours", () => {
  it("has 8 distinct line colours and wraps the index", () => {
    expect(new Set(LINE_COLOURS).size).toBe(8);
    expect(lineColour(0)).toBe(LINE_COLOURS[0]);
    expect(lineColour(9)).toBe(LINE_COLOURS[1]);
  });
});
