#!/usr/bin/env node
// Scores the assistant's grammar on labelled transcripts, no model, no
// browser:
//
//   node evals/assistant/replay.mjs evals/assistant/cases.json
//   node evals/assistant/replay.mjs --from-events <dir> [--pages pages.json] > to_label.json
//
// The first prints the measures and every miss. The second turns a
// draft's assistant event files (sheet_edit/event-assistant-*.json,
// downloaded from its upload) into a case file whose `expect` is left to
// fill by hand; `pages` are the draft's lab pages (the lab view's
// `labPages(view)`), needed to replay column questions.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { caseFromEvent, failures, judge, report } from "./replay-logic.mjs";

const args = process.argv.slice(2);
const flag = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : null;
};

if (flag("--from-events")) {
  const dir = flag("--from-events");
  const pages = flag("--pages") ? JSON.parse(readFileSync(flag("--pages"), "utf8")) : [];
  const files = readdirSync(dir).filter((f) => /^event-assistant-.*\.json$/.test(f)).sort();
  const cases = files.map((f) => caseFromEvent(JSON.parse(readFileSync(join(dir, f), "utf8")), f.replace(/\.json$/, "")));
  process.stdout.write(`${JSON.stringify({ about: `labelled from ${dir}`, pages, shown: 0, cases }, null, 2)}\n`);
} else {
  const file = args.find((a) => !a.startsWith("--"));
  if (!file) {
    process.stderr.write("usage: replay.mjs <cases.json> | --from-events <dir> [--pages pages.json]\n");
    process.exit(2);
  }
  const data = JSON.parse(readFileSync(file, "utf8"));
  const judged = data.cases.map((c) => judge(c, data.pages, data.shown ?? 0));
  process.stdout.write(`${report(judged)}\n`);
  process.exit(failures(judged).length ? 1 : 0);
}
