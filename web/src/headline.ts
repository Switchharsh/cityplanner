// Headline sentence. The text is written by `metro export` from the comparison rules
// (design section 8); the site never composes a claim of its own.

import type { Summary } from "./types";

export const NO_HEADLINE = "Results for this run are not available yet.";

export function headlineText(summary: Pick<Summary, "headline"> | null | undefined): string {
  const t = summary?.headline?.text?.trim();
  return t ? t : NO_HEADLINE;
}

/** Short status line under the headline, from the run fields only. */
export function runStatus(summary: Summary): string {
  const { generation, finished } = summary.run;
  return finished ? `Finished after ${generation} generations.` : `Still evolving: ${generation} generations so far.`;
}
