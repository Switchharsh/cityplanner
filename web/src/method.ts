// Method page: static text plus the run identity and modelled mode split from the data files.

import "./style.css";
import { createDataSource, DataError, isSample } from "./data";
import { byId, h } from "./dom";
import { dateTime, integer, percent } from "./format";
import type { Networks, Summary } from "./types";

const source = createDataSource(`${import.meta.env.BASE_URL}data`);

function renderRun(s: Summary): void {
  const rows: [string, string][] = [
    ["City", s.city],
    ["Run", s.run.id],
    ["Seed", integer(s.run.seed)],
    ["Generations", `${integer(s.run.generation)}${s.run.finished ? " (finished)" : " (still running)"}`],
    ["Champion from generation", integer(s.run.champion_generation)],
    ["Exported", dateTime(s.generated_at)],
  ];
  byId("run").replaceChildren(...rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

function renderModes(n: Networks): void {
  const nets: [string, keyof Networks["networks"]][] = [
    ["S-Bahn only", "baseline"],
    ["Real U-Bahn", "real"],
    ["Evolved", "champion"],
  ];
  const modes = ["walk", "cycle", "car", "rail"] as const;
  const table = h(
    "table",
    { class: "figures" },
    h("caption", { class: "sr-only" }, "Modelled share of trips by mode"),
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Modelled share"), ...modes.map((m) => h("th", { scope: "col" }, m[0].toUpperCase() + m.slice(1))))),
    h(
      "tbody",
      {},
      ...nets.map(([label, key]) =>
        h("tr", {}, h("th", { scope: "row" }, label), ...modes.map((m) => h("td", {}, percent(n.networks[key].metrics.mode_shares[m])))),
      ),
    ),
  );
  byId("mode-split").replaceChildren(h("div", { class: "table-wrap" }, table));
}

async function start(): Promise<void> {
  const [s, n] = await Promise.allSettled([source.loadSummary(), source.loadNetworks()]);
  const fail = (r: PromiseRejectedResult) =>
    h("p", { class: "na", role: "alert" }, r.reason instanceof DataError ? `${r.reason.file} ${r.reason.reason}.` : "The result files could not be loaded.");
  if (s.status === "fulfilled") renderRun(s.value);
  else byId("run").replaceWith(fail(s));
  if (n.status === "fulfilled") renderModes(n.value);
  else byId("mode-split").replaceChildren(fail(n));
  byId("sample-banner").hidden = !isSample(
    s.status === "fulfilled" ? s.value : null,
    n.status === "fulfilled" ? n.value : null,
  );
}

void start();
