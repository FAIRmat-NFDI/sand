#!/usr/bin/env node
// Scores the assistant's grammar on labelled transcripts, no model, no
// browser:
//
//   node evals/assistant/replay.mjs evals/assistant/cases.json
//   node evals/assistant/replay.mjs --from-events <dir> --view <sheet-view.json> > to_label.json
//
// The first prints the measures and every miss; exit 1 on a miss that is
// not known. The second turns a draft's assistant event files
// (sheet_edit/event-assistant-*.json, downloaded from its upload) into a
// case file whose `expect` is left to fill by hand. `--view` is the
// draft's sheet view as the API gives it
// (GET /api/input-collections/<upload>/sheet-view?collection_entry_id=...):
// the lab pages are built from it as the lab view builds them, so that
// column questions can be replayed.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { labPages } from "../../src/sand/apis/static/lab-logic.js";
import { caseFromEvent, failures, judge, report } from "./replay-logic.mjs";

const USAGE = "usage: replay.mjs <cases.json> | --from-events <dir> --view <sheet-view.json>\n";
const args = process.argv.slice(2);
const flags = {};
const positional = [];
for (let i = 0; i < args.length; i++) {
  if (args[i].startsWith("--")) {
    if (i + 1 >= args.length || args[i + 1].startsWith("--")) fail(`${args[i]} needs a value\n`);
    flags[args[i]] = args[++i];
  } else positional.push(args[i]);
}

function fail(message) {
  process.stderr.write(message + USAGE);
  process.exit(2);
}

if (flags["--from-events"]) {
  if (!flags["--view"]) fail("--view is needed: without the draft's pages no column question can be replayed\n");
  const dir = flags["--from-events"];
  const pages = labPages(JSON.parse(readFileSync(flags["--view"], "utf8")));
  // the names hold the time, zero-padded: name order is time order
  const files = readdirSync(dir).filter((f) => /^event-assistant-.*\.json$/.test(f)).sort();
  const cases = files.map((f) => caseFromEvent(JSON.parse(readFileSync(join(dir, f), "utf8")), f.replace(/\.json$/, "")));
  process.stdout.write(`${JSON.stringify({ about: `labelled from ${dir}; each case's \`shown\` is the step its recording started on`, pages, cases }, null, 2)}\n`);
} else {
  if (positional.length !== 1) fail("");
  const data = JSON.parse(readFileSync(positional[0], "utf8"));
  const judged = data.cases.map((c) => judge(c, data.pages, c.shown ?? data.shown ?? 0));
  process.stdout.write(`${report(judged)}\n`);
  process.exit(failures(judged).length ? 1 : 0);
}
