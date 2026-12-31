import assert from "node:assert/strict";
import { test } from "node:test";

import { NOTHING_TO_REPEAT, OUT_OF_SCOPE, UNCLEAR, answer, checkRequest, feedbackLine, repeatLine, sheetOutline, sorryLine, stopLine, toSpeak } from "../../src/sand/apis/static/assistant/assistant-logic.js";
import { matchColumn } from "../../src/sand/apis/static/assistant/columns-logic.js";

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
  assert.deepEqual(check({ kind: "query", query: "samples" }), { kind: "query", query: "samples", step: "info" });
  // the Experiment Info is named, never numbered: step 0 is no step
  assert.deepEqual(check({ kind: "query", query: "empty", step: "info" }), { kind: "query", query: "empty", step: "info" });
  assert.deepEqual(check({ kind: "query", query: "column", step: "info", column: "Batch" }), { kind: "query", query: "column", step: "info", column: "Batch" });
  assert.deepEqual(check({ kind: "query", query: "column", step: 0, column: "Batch" }), { kind: "query", query: "step", step: 0 });
  assert.equal(answer({ query: "step", step: 0 }, PAGES), "No step 0. The last is 2.");
  assert.equal(answer({ query: "step", step: 3 }, [PAGES[0]]), "No step 3. The sheet has no steps.");
  assert.equal(answer({ query: "step", step: "info" }, []), "There is no Experiment Info page.");
  // on the Experiment Info page a question without a step is about it
  assert.deepEqual(check({ kind: "query", query: "empty" }, 0), { kind: "query", query: "empty", step: "info" });
  assert.equal(answer(check({ kind: "query", query: "column", column: "Batch" }, 0), PAGES), "Experiment Info, batch: 275nmPbI2.");
  // the page's name, if the reader gives one, must fit it
  assert.deepEqual(check({ kind: "action", action: "step", step: "info", name: "Experiment Info" }), { kind: "action", action: "step", step: "info" });
  assert.deepEqual(check({ kind: "action", action: "step", step: "info", name: "Annealing" }), { kind: "unknown" });
  // a column the step does not have is said so, in a short line
  const missing = check(column(1, "rotation speed"));
  assert.deepEqual(missing, { kind: "query", query: "nocolumn", step: 1, said: "rotation speed" });
  assert.equal(answer(missing, PAGES), "Step 1, Cleaning UV-Ozone has no rotation speed.");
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

test("answers come from the pages", () => {
  assert.equal(ask(column(2, "rotation speed")), "Step 2, Spin Coating, rotation speed: 3000 rpm.");
  assert.equal(ask(column(2, "spin delay")), "Step 2, Spin Coating, spin delay: not filled yet.");
  assert.equal(
    ask({ kind: "query", query: "empty", step: 2 }),
    "Step 2, Spin Coating: 2 not filled: spin delay, notes; 1 for some samples only: spin time.",
  );
  assert.equal(ask(column(2, "spin time")), "Step 2, Spin Coating, spin time: 30 s, empty for some samples.");
  assert.equal(ask({ kind: "query", query: "empty", step: 1 }), "Step 1, Cleaning UV-Ozone: everything is filled.");
  assert.equal(ask({ kind: "query", query: "step", step: 1 }), "Step 1, Cleaning UV-Ozone: time 15.");
  assert.equal(
    ask({ kind: "query", query: "step", step: 2 }),
    "Step 2, Spin Coating, Ethanolwashing, washing: solvent 1 name Ethanol; solvent 1 volume 80 uL; rotation speed 3000 rpm; annealing temperature 100 °C; spin time 30 s, empty for some samples. 2 not filled.",
  );
  assert.equal(ask({ kind: "query", query: "samples" }), "42 samples.");
  assert.equal(ask({ kind: "query", query: "where" }), "Step 2, Spin Coating.");
  assert.equal(ask({ kind: "query", query: "step", step: 9 }), "No step 9. The last is 2.");
});

test("the out-of-scope line and the feedback lines", () => {
  assert.equal(feedbackLine({ action: "step", step: 3 }), "→ step 3");
  assert.equal(feedbackLine({ action: "step", step: "info" }), "→ Experiment Info");
});

test("the line when a step action has nowhere to go", () => {
  const pages = [{ position: 0, title: "Experiment Info" }, { position: 1, title: "1. Spin Coating" }, { position: 2, title: "2. Annealing" }];
  assert.equal(stopLine({ action: "next" }, pages, 2), "This is the last step.");
  assert.equal(stopLine({ action: "previous" }, pages, 1), "This is the first step.");
  assert.equal(stopLine({ action: "previous" }, pages, 0), "This is the Experiment Info, before the first step.");
  assert.equal(stopLine({ action: "step", step: 7 }, pages, 1), "No step 7. The last is 2.");
  assert.equal(stopLine({ action: "step", step: 0 }, pages, 1), "No step 0. The last is 2.");
  assert.equal(feedbackLine({ action: "next" }), "→ next step");
});

// six samples in sheet rows 3–8; the Experiment Info names two groups
const BY_SAMPLE = (() => {
  const rows = [3, 4, 5, 6, 7, 8];
  const temperature = { unit: "°C", type: "float", values: [{ value: "100", rows: [3, 4, 5] }, { value: "120", rows: [6, 7] }, { value: null, rows: [8] }] };
  const cells = { "Annealing temperature [°C]": temperature, Solvent: { unit: null, values: [{ value: "DMF" }] }, Notes: { unit: null, values: [{ value: "ok", rows: [3] }, { value: null, rows: [4, 5, 6, 7, 8] }] } };
  const variation = { unit: null, values: [{ value: "15min", rows: [3, 4, 5] }, { value: "20min", rows: [6, 7, 8] }] };
  return [
    { position: 0, title: "Experiment Info", sub: ["6 samples"], rows: [], unfilled: [], samples: rows.map((row) => ({ label: String(row - 2), name: String(row - 2), subbatch: null, row })), cells: { Variation: variation } },
    {
      position: 1,
      title: "1. Annealing",
      sub: [],
      rows: [
        { name: "Annealing temperature [°C]", value: "100 / 120 °C · some empty", partly: true },
        { name: "Solvent", value: "DMF", partly: false },
        { name: "Notes", value: "ok · some empty", partly: true },
      ],
      unfilled: ["Atmosphere"],
      cells,
    },
  ];
})();
const about = (request) => answer(checkRequest({ kind: "query", step: 1, ...request }, BY_SAMPLE, 0), BY_SAMPLE);
const T = "Step 1, Annealing, annealing temperature: ";
const temperature = (samples) => about({ query: "column", column: "annealing temperature", samples });

test("a column for the samples asked is answered sample by sample", () => {
  assert.equal(temperature({ numbers: [1, 2] }), T + "samples 1–2: 100 °C.");
  assert.equal(temperature({ numbers: [3, 4] }), T + "sample 3: 100 °C; sample 4: 120 °C.");
  assert.equal(temperature({ numbers: [6, 9] }), T + "sample 6: not filled; no sample 9.");
  assert.equal(temperature({ numbers: [9] }), "Step 1, Annealing: no sample 9.");
  // one value for all samples
  assert.equal(about({ query: "column", column: "solvent", samples: { numbers: [3] } }), "Step 1, Annealing, solvent: sample 3: DMF.");
  // no samples asked, or pages without them by sample: the column as a whole
  assert.equal(about({ query: "column", column: "solvent" }), "Step 1, Annealing, solvent: DMF.");
  assert.equal(answer({ query: "column", step: 2, column: "Rotation speed [rpm]", samples: { numbers: [1] } }, PAGES), answer({ query: "column", step: 2, column: "Rotation speed [rpm]" }, PAGES));
});

test("samples are asked by range, from an end, all, or as a group", () => {
  assert.equal(temperature({ ranges: [[2, 5]] }), T + "samples 2–3: 100 °C; samples 4–5: 120 °C.");
  assert.equal(temperature({ ranges: [[1, 3]] }), T + "samples 1–3: 100 °C.");
  assert.equal(temperature({ ranges: [[10, 12]] }), "Step 1, Annealing: no samples 10–12.");
  assert.equal(temperature({ first: 2 }), T + "samples 1–2: 100 °C.");
  assert.equal(temperature({ last: 2 }), T + "sample 5: 120 °C; sample 6: not filled.");
  // each sample: the samples by their value
  assert.equal(temperature({ all: true }), T + "samples 1–3: 100 °C; samples 4–5: 120 °C; sample 6: not filled.");
  // a group named by a value of another column, as it is said
  const group = (value, more = {}) => temperature({ where: { step: "info", column: "variation", value }, ...more });
  assert.equal(group("20 minutes"), T + "samples 4–5: 120 °C; sample 6: not filled.");
  assert.equal(group("15MIN"), T + "samples 1–3: 100 °C.");
  assert.equal(group("40min"), "Step 1, Annealing: no sample with variation 40min.");
  // a group and numbers: the samples in both
  assert.equal(group("20min", { ranges: [[1, 4]] }), T + "sample 4: 120 °C.");
  // the group's column is found in its step, whatever step the reader gave
  assert.equal(temperature({ where: { step: 1, column: "annealing temperature", value: "120 degrees" } }), T + "samples 4–5: 120 °C.");
  assert.equal(temperature({ where: { step: 7, column: "variation", value: "15min" } }), T + "samples 1–3: 100 °C.");
  // many different values are cut
  const many = structuredClone(BY_SAMPLE);
  many[1].cells.Notes.values = [3, 4, 5, 6, 7, 8].map((row) => ({ value: "n" + row, rows: [row] }));
  const notes = answer({ query: "column", step: 1, column: "Notes", samples: { all: true } }, many);
  assert.equal(notes, "Step 1, Annealing, notes: sample 1: n3; sample 2: n4; sample 3: n5; sample 4: n6; and 2 more values.");
});

test("what is empty, and what a step holds, for some samples", () => {
  assert.equal(about({ query: "empty", samples: { numbers: [1] } }), "Step 1, Annealing, sample 1: 1 not filled: atmosphere.");
  assert.equal(about({ query: "empty", samples: { ranges: [[5, 6]] } }), "Step 1, Annealing, samples 5–6: 3 not filled: annealing temperature, notes, atmosphere.");
  assert.equal(about({ query: "step", samples: { numbers: [1] } }), "Step 1, Annealing, sample 1: annealing temperature 100 °C; solvent DMF; notes ok.");
  assert.equal(about({ query: "step", samples: { ranges: [[3, 4]] } }), "Step 1, Annealing, samples 3–4: annealing temperature 100 °C / 120 °C; solvent DMF.");
});

test("which samples have a value, or none", () => {
  const which = (column, value) => about({ query: "which", column, value });
  assert.equal(which("annealing temperature", "120 degrees"), "Step 1, Annealing, annealing temperature 120 degrees: samples 4–5 (2).");
  assert.equal(which("annealing temperature", "100"), "Step 1, Annealing, annealing temperature 100: samples 1–3 (3).");
  assert.equal(which("annealing temperature", "10"), "Step 1, Annealing, annealing temperature 10: no sample.");
  assert.equal(which("annealing temperature", null), "Step 1, Annealing, annealing temperature not filled: sample 6.");
  assert.equal(which("solvent", "dmf"), "Step 1, Annealing, solvent dmf: all 6 samples.");
  // a column nobody filled is empty for all; with a value, for none
  assert.equal(which("atmosphere", null), "Step 1, Annealing, atmosphere not filled: all 6 samples.");
  assert.equal(which("atmosphere", "N2"), "Step 1, Annealing, atmosphere N2: no sample.");
  assert.equal(which("boiling point", "5"), "Step 1, Annealing has no boiling point.");
});

test("a column is pointed at by the value next to it", () => {
  const one = (value) => ({ unit: null, values: [{ value }] });
  const cells = { "Solvent 1": one("ACE"), "Time 1 [s]": { unit: "s", type: "int", values: [{ value: "30" }] }, "Solvent 2": one("IPA"), "Time 2 [s]": { unit: "s", type: "int", values: [{ value: "60" }] }, "Material name": one("PbI2"), "Thickness [nm]": { unit: "nm", type: "float", values: [{ value: "275" }] } };
  const rows = Object.entries(cells).map(([name, cell]) => ({ name, value: cell.values[0].value + (cell.unit ? " " + cell.unit : ""), partly: false }));
  const pages = [
    { position: 0, title: "Experiment Info", sub: [], rows: [], unfilled: [], cells: {} },
    { position: 1, title: "1. Cleaning", sub: [], rows, unfilled: ["Temperature 1 [°C]", "Temperature 2 [°C]"], cells },
  ];
  const check = (column, anchor) => checkRequest({ kind: "query", query: "column", step: 1, column, anchor }, pages, 0);
  const ask = (column, anchor) => answer(check(column, anchor), pages);
  // the value's column has a number: the asked column of that number
  assert.equal(ask("Time 1", { column: "Solvent 1", value: "acetone" }), "Step 1, Cleaning, time 1: 30 s.");
  assert.equal(ask("Time 1", { column: "Solvent 1", value: "IPA" }), "Step 1, Cleaning, time 2: 60 s.");
  assert.equal(ask("time", { value: "ipa" }), "Step 1, Cleaning, time 2: 60 s.");
  assert.equal(ask("temperature", { column: "Solvent", value: "IPA" }), "Step 1, Cleaning, temperature 2: not filled yet.");
  // no number: the plain column of the step
  assert.equal(ask("thickness", { column: "Material name", value: "PbI2" }), "Step 1, Cleaning, thickness: 275 nm.");
  // a value no column of the step holds is said, never guessed
  assert.equal(ask("Time 1", { column: "Solvent 1", value: "ethanol" }), "Step 1, Cleaning has no ethanol.");
  // the value is there, but nothing asked is next to it: said so, never
  // another group's column
  assert.equal(ask("thickness", { column: "Solvent", value: "IPA" }), "Step 1, Cleaning has no thickness for IPA.");
  // the asked column in the transcriber's words: next to the value, the
  // one column sharing a word with it is meant
  const volumes = structuredClone(pages);
  volumes[1].cells = { "Solvent 1 name": one("DMF"), "Solvent 1 volume [uL]": { unit: "uL", type: "float", values: [{ value: "800" }] }, "Solvent 1 concentration [M]": { unit: "M", type: "float", values: [{ value: "1.2" }] }, "Solvent 2 name": one("Ethanol"), "Solvent 2 volume [uL]": { unit: "uL", type: "float", values: [{ value: "200" }] }, "Solvent 2 concentration [M]": { unit: "M", type: "float", values: [{ value: "0.5" }] } };
  volumes[1].rows = Object.entries(volumes[1].cells).map(([name, cell]) => ({ name, value: cell.values[0].value + (cell.unit ? " " + cell.unit : ""), partly: false }));
  volumes[1].unfilled = [];
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "solution volume", anchor: { value: "Ethanol" } }, volumes, 0), volumes), "Step 1, Cleaning, solvent 2 volume: 200 uL.");
  // a filler word shared by accident is no match
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "the amount of", anchor: { value: "Ethanol" } }, volumes, 0), volumes), "Step 1, Cleaning has no the amount of for Ethanol.");
  // two columns share the word: still not guessed
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "solvent", anchor: { value: "Ethanol" } }, volumes, 0), volumes), "Step 1, Cleaning has no solvent for Ethanol.");
  const alone = structuredClone(pages);
  alone[1].cells = { "Material name": one("PbI2"), "Thickness [nm]": { unit: "nm", type: "float", values: [{ value: "275" }] }, "Material name 1": one("C60") };
  alone[1].unfilled = [];
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "thickness", anchor: { value: "C60" } }, alone, 0), alone), "Step 1, Cleaning has no thickness for C60.");
  // a column that holds the value exactly, before one that starts with it
  const layers = structuredClone(pages);
  layers[1].cells = { "Material name": one("C60+BCP"), "Thickness [nm]": { unit: "nm", type: "float", values: [{ value: "9" }] }, "Material name 1": one("C60"), "Thickness 1 [nm]": { unit: "nm", type: "float", values: [{ value: "20" }] } };
  layers[1].rows = Object.entries(layers[1].cells).map(([name, cell]) => ({ name, value: cell.values[0].value + (cell.unit ? " " + cell.unit : ""), partly: false }));
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "Thickness 1", anchor: { column: "Material name 1", value: "c60" } }, layers, 0), layers), "Step 1, Cleaning, thickness 1: 20 nm.");
  // for some samples, each sample's own row says which column holds it
  const mixed = structuredClone(pages);
  mixed[0].samples = [3, 4, 5].map((row) => ({ label: String(row - 2), name: String(row - 2), subbatch: null, row }));
  mixed[1].cells["Solvent 1"] = { unit: null, values: [{ value: "ACE", rows: [3] }, { value: "DMF", rows: [4, 5] }] };
  mixed[1].cells["Solvent 2"] = { unit: null, values: [{ value: "IPA", rows: [3] }, { value: "ACE", rows: [4] }, { value: "IPA", rows: [5] }] };
  const acetone = (samples) => answer(checkRequest({ kind: "query", query: "column", step: 1, column: "time", anchor: { value: "acetone" }, samples }, mixed, 0), mixed);
  assert.equal(acetone({ numbers: [2] }), "Step 1, Cleaning, time of the acetone: sample 2: 60 s.");
  assert.equal(acetone({ all: true }), "Step 1, Cleaning, time of the acetone: sample 1: 30 s; sample 2: 60 s; sample 3: no acetone.");
  // no samples named: still only the rows that hold the value
  assert.equal(acetone(undefined), "Step 1, Cleaning, time of the acetone: sample 1: 30 s; sample 2: 60 s.");
  // without the sheet by row, samples or not: the column as a whole
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "time", anchor: { value: "IPA" }, samples: { numbers: [1] } }, pages, 0), pages), "Step 1, Cleaning, time 2: 60 s.");
  // two columns hold the value: both are said
  const twice = structuredClone(pages);
  twice[1].cells["Solvent 2"] = one("ACE");
  assert.equal(answer(checkRequest({ kind: "query", query: "column", step: 1, column: "time", anchor: { value: "acetone" } }, twice, 0), twice), "Step 1, Cleaning, time 1: 30 s. time 2: 60 s.");
});

test("a value said with a unit is compared in the column's unit", () => {
  const pages = structuredClone(BY_SAMPLE);
  pages[1].cells["Spin time [s]"] = { unit: "s", type: "int", values: [{ value: "1", rows: [3] }, { value: "60", rows: [4] }, { value: "90", rows: [5, 6, 7, 8] }] };
  pages[1].rows.push({ name: "Spin time [s]", value: "1–90 s", partly: false });
  const which = (value) => answer(checkRequest({ kind: "query", query: "which", step: 1, column: "spin time", value }, pages, 0), pages);
  assert.equal(which("1 minute"), "Step 1, Annealing, spin time 1 minute: sample 2.");
  assert.equal(which("60 seconds"), "Step 1, Annealing, spin time 60 seconds: sample 2.");
  assert.equal(which("1"), "Step 1, Annealing, spin time 1: sample 1.");
  assert.equal(which("1.5 min"), "Step 1, Annealing, spin time 1.5 min: samples 3–6 (4).");
  // a unit that is not the column's kind matches nothing
  assert.equal(which("60 rpm"), "Step 1, Annealing, spin time 60 rpm: no sample.");
});

test("a numeric column's values are compared as numbers, however the sheet writes them", () => {
  const pages = structuredClone(BY_SAMPLE);
  // as sheet_edit/formulas.py as_text writes small and large values
  pages[1].cells["Pressure [mbar]"] = { unit: "mbar", type: "float", values: [{ value: "1e-05", rows: [3] }, { value: "2e-05", rows: [4] }, { value: "1.5e+16", rows: [5] }, { value: "10", rows: [6] }, { value: "n/a", rows: [7, 8] }] };
  pages[1].rows.push({ name: "Pressure [mbar]", value: "5 different values", partly: false });
  const which = (value) => answer(checkRequest({ kind: "query", query: "which", step: 1, column: "pressure", value }, pages, 0), pages).replace("Step 1, Annealing, pressure " + value + ": ", "");
  assert.equal(which("0.00001"), "sample 1.");
  assert.equal(which("0.00001 mbar"), "sample 1.");
  assert.equal(which("1e-5"), "sample 1.");
  assert.equal(which("0.00002"), "sample 2.");
  assert.equal(which("15000000000000000"), "sample 3.");
  // never by its first digits: 1 is not 10, nor 1e-05
  assert.equal(which("1"), "no sample.");
  // what is no number in it is found as written
  assert.equal(which("n/a"), "samples 5–6 (2).");
  assert.equal(which("n"), "no sample.");
  // the group of samples and the value next to a column, by the same rule
  const group = answer(checkRequest({ kind: "query", query: "column", step: 1, column: "annealing temperature", samples: { where: { step: 1, column: "pressure", value: "0.00001" } } }, pages, 0), pages);
  assert.equal(group, T + "sample 1: 100 °C.");
});

test("samples whose labels repeat across subbatches are named with their subbatch", () => {
  const pages = structuredClone(BY_SAMPLE);
  pages[0].samples = [3, 4, 5, 6, 7, 8].map((row) => ({ label: String(((row - 3) % 3) + 1), name: (((row - 3) % 3) + 1) + " of subbatch " + (row < 6 ? 0 : 1), row }));
  const text = answer(checkRequest({ kind: "query", query: "column", step: 1, column: "annealing temperature", samples: { numbers: [1] } }, pages, 0), pages);
  assert.equal(text, "Step 1, Annealing, annealing temperature: sample 1 of subbatch 0: 100 °C; sample 1 of subbatch 1: 120 °C.");
});

test("only a numeric column's values are numbers", () => {
  const pages = structuredClone(BY_SAMPLE);
  pages[1].cells.Code = { unit: null, type: "text", values: [{ value: "001", rows: [3] }, { value: "1", rows: [4] }, { value: "10", rows: [5, 6, 7, 8] }] };
  pages[1].rows.push({ name: "Code", value: "3 different values", partly: false });
  const which = (value) => answer(checkRequest({ kind: "query", query: "which", step: 1, column: "code", value }, pages, 0), pages);
  assert.equal(which("001"), "Step 1, Annealing, code 001: sample 1.");
  assert.equal(which("1"), "Step 1, Annealing, code 1: sample 2.");
  // in a numeric column 100 is "100.0" too
  pages[1].cells["Annealing temperature [°C]"].values[0].value = "100.0";
  assert.equal(answer(checkRequest({ kind: "query", query: "which", step: 1, column: "annealing temperature", value: "100" }, pages, 0), pages), "Step 1, Annealing, annealing temperature 100: samples 1–3 (3).");
});

test("samples are found by their label as it is said, and named as the overview names them", () => {
  const pages = structuredClone(BY_SAMPLE);
  const named = (labels, extra = {}) => labels.map((label, i) => ({ label, name: label ?? "row " + (i + 3), subbatch: null, row: i + 3, ...extra }));
  const ask = (samples) => answer(checkRequest({ kind: "query", query: "column", step: 1, column: "annealing temperature", samples }, pages, 0), pages);
  // "01" is sample 1, "A1" is said as it is written
  pages[0].samples = named(["01", "02", "A1", "A2", null, "7"]);
  assert.equal(ask({ numbers: ["1"] }), T + "sample 01: 100 °C.");
  assert.equal(ask({ numbers: ["a1", "A2"] }), T + "sample A1: 100 °C; sample A2: 120 °C.");
  assert.equal(ask({ ranges: [[1, 2]] }), T + "samples 01, 02: 100 °C.".replace("01, 02", "01 and 02"));
  // a row without a label is named by its row
  assert.equal(ask({ all: true }), T + "samples 01, 02 and A1: 100 °C; samples A2 and row 7: 120 °C; sample 7: not filled.");
  // the samples of a subbatch
  pages[0].samples = [3, 4, 5, 6, 7, 8].map((row) => ({ label: String(((row - 3) % 3) + 1), name: (((row - 3) % 3) + 1) + " of subbatch " + (row < 6 ? 0 : 1), subbatch: row < 6 ? "0" : "1", row }));
  assert.equal(ask({ where: { column: "Subbatch", value: "0" } }), T + "samples 1–3 of subbatch 0: 100 °C.");
  assert.equal(ask({ where: { column: "sub batch", value: 1 } }), T + "samples 1–2 of subbatch 1: 120 °C; sample 3 of subbatch 1: not filled.");
  assert.equal(ask({ where: { column: "Subbatch", value: "5" } }), "Step 1, Annealing: no sample with subbatch 5.");
});

test("spoken: the answers to questions, not actions or refusals", () => {
  const done = [
    { request: { kind: "action" }, reply: "Step 5, Annealing.", ok: true },
    { request: { kind: "query" }, reply: "Step 5, Annealing: 2 not filled: thickness, time.", ok: true },
    { request: { kind: "unknown" }, reply: "Sorry, I cannot do that.", ok: false },
  ];
  assert.equal(toSpeak(done), "Step 5, Annealing: 2 not filled: thickness, time.");
  assert.equal(toSpeak(done.slice(0, 1)), "");
  // a repeat is spoken too, "nothing to repeat" as well: the user did not hear
  assert.equal(toSpeak([{ request: { kind: "action", action: "repeat" }, ...repeatLine("Step 5, Annealing.") }]), "Step 5, Annealing.");
  assert.equal(toSpeak([{ request: { kind: "action", action: "repeat" }, ...repeatLine("") }]), NOTHING_TO_REPEAT);
});

test("repeat: the last answer, or that there is none yet", () => {
  assert.deepEqual(repeatLine("Step 2, rotation speed: 3000 rpm."), { reply: "Step 2, rotation speed: 3000 rpm.", ok: true });
  assert.deepEqual(repeatLine(""), { reply: NOTHING_TO_REPEAT, ok: false });
  // a repeat passes the check as any action
  assert.deepEqual(checkRequest({ kind: "action", action: "repeat" }, PAGES, 0), { kind: "action", action: "repeat" });
});
