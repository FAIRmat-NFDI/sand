import assert from "node:assert/strict";
import { test } from "node:test";

import { OUT_OF_SCOPE, UNCLEAR, answer, checkRequest, feedbackLine, grounded, matchColumn, sheetOutline, sorryLine } from "../../src/sand/apis/static/assistant/assistant-logic.js";

const PAGES = [
  { position: 0, label: "Experiment Info", title: "Experiment Info", sub: ["42 samples"], rows: [{ name: "Batch", value: "275nmPbI2" }], unfilled: ["Notes"] },
  {
    position: 1,
    label: "1: Cleaning UV-Ozone",
    title: "1. Cleaning UV-Ozone",
    sub: [],
    rows: [{ name: "Time [minute]", value: "15" }],
    unfilled: [],
  },
  {
    position: 2,
    label: "2: Spin Coating",
    title: "2. Spin Coating",
    sub: ["Ethanolwashing", "washing"],
    rows: [
      { name: "Solvent 1 name", value: "Ethanol" },
      { name: "Solvent 1 volume [uL]", value: "80 uL" },
      { name: "Rotation speed [rpm]", value: "3000 rpm" },
      { name: "Annealing temperature [°C]", value: "100 °C" },
      { name: "Spin time [s]", value: "30 s · some empty", partly: true },
    ],
    unfilled: ["Spin Delay [s]", "Notes"],
  },
];


const column = (step, name) => ({ kind: "query", query: "column", step, column: name });
// a reader's request, checked as the page checks it (step 2 on the screen)
const check = (request, index = 2) => checkRequest(request, PAGES, index);

test("the reader gets the sheet's steps and column names, no values", () => {
  const outline = sheetOutline(PAGES);
  assert.deepEqual(outline[2], {
    position: 2,
    title: "2. Spin Coating",
    sub: ["Ethanolwashing", "washing"],
    columns: ["Solvent 1 name", "Solvent 1 volume [uL]", "Rotation speed [rpm]", "Annealing temperature [°C]", "Spin time [s]", "Spin Delay [s]", "Notes"],
  });
  assert.ok(!JSON.stringify(outline).includes("Ethanol\""));
});

test("a reader's request is checked against the sheet", () => {
  // the column as the sheet writes it, however the reader spelled it
  assert.deepEqual(check(column(2, "rotation speed")), column(2, "Rotation speed [rpm]"));
  assert.deepEqual(check(column(2, "Spin Delay [s]")), column(2, "Spin Delay [s]"));
  // no step named: the one on the screen
  assert.deepEqual(check({ kind: "query", query: "column", column: "Time" }, 1), column(1, "Time [minute]"));
  assert.deepEqual(check({ kind: "query", query: "empty" }), { kind: "query", query: "empty", step: 2 });
  assert.deepEqual(check({ kind: "query", query: "where", step: 7 }), { kind: "query", query: "where", step: 2 });
  assert.deepEqual(check({ kind: "query", query: "samples" }), { kind: "query", query: "samples", step: 0 });
  // a column the step does not have is said so, in a short line
  const missing = check(column(1, "rotation speed"));
  assert.deepEqual(missing, { kind: "query", query: "nocolumn", step: 1, said: "rotation speed" });
  assert.equal(answer(missing, PAGES).text, "Step 1, Cleaning UV-Ozone has no rotation speed.");
  // the step's type as the reader read it: checked against the number
  const go2 = { kind: "action", action: "step", step: 2 };
  assert.deepEqual(check({ ...go2, name: "Spin Coating" }), go2);
  assert.deepEqual(check({ ...go2, name: "2. spin coating" }), go2);
  assert.deepEqual(check({ ...go2, name: "Cleaning UV-Ozone" }), { kind: "unknown" });
  assert.deepEqual(check({ ...column(2, "rotation speed"), name: "Cleaning" }), { kind: "unknown" });
  assert.deepEqual(check({ ...column(2, "rotation speed"), name: "Spin Coating" }), column(2, "Rotation speed [rpm]"));
  // a step the sheet does not have: the answer says so, whatever the name
  assert.deepEqual(check({ kind: "action", action: "step", step: 40, name: "Annealing" }), { kind: "action", action: "step", step: 40 });
  // why a request is none sand knows is kept for its line
  assert.deepEqual(check({ kind: "unknown", why: "outside", step: 3 }), { kind: "unknown", why: "outside" });
  assert.equal(sorryLine({ kind: "unknown", why: "outside" }), OUT_OF_SCOPE);
  assert.equal(sorryLine({ kind: "unknown" }), UNCLEAR);
  // a step the sheet does not have: the answer says so
  assert.deepEqual(check(column(9, "rotation speed")), { kind: "query", query: "step", step: 9 });
  assert.deepEqual(check({ kind: "action", action: "step", step: 9 }), { kind: "action", action: "step", step: 9 });
  assert.deepEqual(check({ kind: "unfinished", words: "x" }), { kind: "unfinished" });
});

test("matchColumn is strict enough", () => {
  const headers = ["Solvent 1 name", "Solvent 2 name", "Rotation speed [rpm]"];
  assert.equal(matchColumn("rotation speed", headers), "Rotation speed [rpm]");
  assert.equal(matchColumn("rotation spede", headers), "Rotation speed [rpm]");
  assert.equal(matchColumn("solvent name", headers), null); // two equally close
  assert.equal(matchColumn("solvent 2 name", ["Solvent 1 name"]), null); // another number
  assert.equal(matchColumn("sample area", ["Sample", "Sample area [cm^2]"]), "Sample area [cm^2]"); // exact beats contained
  assert.equal(matchColumn("material", ["Material name", "Material name 1"]), "Material name");
  assert.equal(matchColumn("sub batch", ["Batch", "Subbatch"]), "Subbatch");
  assert.equal(matchColumn("no", ["Notes"]), null);
  assert.equal(matchColumn("boiling point", headers), null);
  assert.equal(matchColumn("", headers), null);
});


const ask = (request, index = 2) => answer(check(request, index), PAGES);

test("answers come from the pages and name their facts", () => {
  assert.deepEqual(ask(column(2, "rotation speed")), {
    text: "Step 2, Spin Coating, rotation speed: 3000 rpm.",
    facts: [{ step: 2, name: "Rotation speed [rpm]", value: "3000 rpm" }],
  });
  assert.equal(ask(column(2, "spin delay")).text, "Step 2, Spin Coating, spin delay: not filled yet.");
  assert.equal(
    ask({ kind: "query", query: "empty", step: 2 }).text,
    "Step 2, Spin Coating: 2 not filled: spin delay, notes; 1 for some samples only: spin time.",
  );
  assert.equal(ask(column(2, "spin time")).text, "Step 2, Spin Coating, spin time: 30 s, empty for some samples.");
  assert.equal(ask({ kind: "query", query: "empty", step: 1 }).text, "Step 1, Cleaning UV-Ozone: everything is filled.");
  assert.equal(ask({ kind: "query", query: "step", step: 1 }).text, "Step 1, Cleaning UV-Ozone: time 15.");
  assert.equal(
    ask({ kind: "query", query: "step", step: 2 }).text,
    "Step 2, Spin Coating, Ethanolwashing, washing: solvent 1 name Ethanol; solvent 1 volume 80 uL; rotation speed 3000 rpm; annealing temperature 100 °C; spin time 30 s, empty for some samples. 2 not filled.",
  );
  assert.equal(ask({ kind: "query", query: "samples" }).text, "42 samples.");
  assert.equal(ask({ kind: "query", query: "where" }).text, "Step 2, Spin Coating.");
  assert.equal(ask({ kind: "query", query: "step", step: 9 }).text, "No step 9. The last is 2.");
});

test("every answer is grounded; a made-up value is not", () => {
  const asked = [column(2, "rotation speed"), column(2, "spin delay"), { kind: "query", query: "empty", step: 2 }, column(2, "spin time"), { kind: "query", query: "samples" }, { kind: "query", query: "step", step: 2 }];
  for (const request of asked) assert.ok(grounded(ask(request).facts, PAGES), JSON.stringify(request));
  assert.equal(grounded([{ step: 2, name: "Rotation speed [rpm]", value: "4000 rpm" }], PAGES), false);
  assert.equal(grounded([{ step: 7, name: "title", value: "x" }], PAGES), false);
  assert.equal(grounded([{ step: 2, name: "samples", value: "Ethanolwashing" }], PAGES), false);
});

test("the out-of-scope line and the feedback lines", () => {
  assert.equal(answer({ query: "weather", step: 2 }, PAGES).text, OUT_OF_SCOPE);
  assert.equal(feedbackLine({ action: "step", step: 3 }), "→ step 3");
  assert.equal(feedbackLine({ action: "next" }), "→ next step");
});

test("a column for the samples asked is answered sample by sample", () => {
  const cells = { "Annealing temperature [°C]": { unit: "°C", values: [{ value: "100", rows: [3, 4] }, { value: "120", rows: [5] }, { value: null, rows: [6] }] }, Solvent: { unit: null, values: [{ value: "DMF" }] } };
  const pages = [
    { position: 0, title: "Experiment Info", sub: [], rows: [], unfilled: [], samples: [3, 4, 5, 6].map((row) => ({ label: String(row - 2), row })) },
    { position: 1, title: "1. Annealing", sub: [], rows: [{ name: "Annealing temperature [°C]", value: "100 / 120 °C · some empty", partly: true }, { name: "Solvent", value: "DMF", partly: false }], unfilled: [], cells },
  ];
  const ask = (column, samples) => answer(checkRequest({ kind: "query", query: "column", step: 1, column, samples }, pages, 0), pages).text;
  assert.equal(ask("annealing temperature", [1, 2]), "Step 1, Annealing, annealing temperature: samples 1 and 2: 100 °C.");
  assert.equal(ask("annealing temperature", [2, 3]), "Step 1, Annealing, annealing temperature: sample 2: 100 °C; sample 3: 120 °C.");
  assert.equal(ask("annealing temperature", [4, 9]), "Step 1, Annealing, annealing temperature: sample 4: not filled; no sample 9.");
  // one value for all samples
  assert.equal(ask("solvent", [3]), "Step 1, Annealing, solvent: sample 3: DMF.");
  // no samples asked, or pages without them by sample: the column as a whole
  assert.equal(ask("solvent", []), "Step 1, Annealing, solvent: DMF.");
  assert.equal(answer({ query: "column", step: 2, column: "Rotation speed [rpm]", samples: [1] }, PAGES).text, answer({ query: "column", step: 2, column: "Rotation speed [rpm]" }, PAGES).text);
});
