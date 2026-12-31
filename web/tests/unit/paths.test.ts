import { describe, expect, it } from "vitest";
import { cityHref } from "../../src/cities";
import { cityBase } from "../../src/data";
import { dataRoot, normalizeBase, siteUrl } from "../../src/paths";

describe("base path", () => {
  it.each([
    [undefined, "/"],
    ["", "/"],
    ["/", "/"],
    ["  ", "/"],
    ["cityplanner", "/cityplanner/"],
    ["/cityplanner", "/cityplanner/"],
    ["/cityplanner/", "/cityplanner/"],
    ["//a//b/", "/a/b/"],
  ])("normalizes %j to %j", (raw, want) => {
    expect(normalizeBase(raw)).toBe(want);
  });

  it.each([
    ["/", "/data", "/method.html", "/"],
    ["/cityplanner/", "/cityplanner/data", "/cityplanner/method.html", "/cityplanner/"],
  ])("builds data and page URLs below %s", (base, data, method, home) => {
    expect(dataRoot(base)).toBe(data);
    expect(siteUrl(base, "method.html")).toBe(method);
    expect(siteUrl(base, "/method.html")).toBe(method);
    expect(siteUrl(base)).toBe(home);
    expect(`${dataRoot(base)}/cities.json`.startsWith(base)).toBe(true);
    expect(cityBase(dataRoot(base), { path: "berlin" })).toBe(`${data}/berlin`);
  });

  it("keeps the sub-path in city links", () => {
    const page = new URL(siteUrl("/cityplanner/", "method.html"), "https://switchharsh.github.io/cityplanner/?city=munich").href;
    expect(page).toBe("https://switchharsh.github.io/cityplanner/method.html");
    expect(cityHref(page, "berlin")).toBe("/cityplanner/method.html?city=berlin");
    expect(cityHref("https://switchharsh.github.io/cityplanner/?city=munich#x", "hamburg")).toBe("/cityplanner/?city=hamburg#x");
  });
});
