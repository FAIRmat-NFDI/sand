import assert from "node:assert/strict";
import { test } from "node:test";

import { gotText, isStepRef, labNotes, labPages, notesOfStep, pageAsked, pageIndex, pageOf, recordingStepText, rowLayout, sheetHeaders, sheetTerms, stepOf, stepStrip } from "../../src/sand/apis/static/lab-logic.js";

const ALL = [3, 4, 5];

function column(id, name, unit = null) {
  return { column_id: id, header: unit ? name + " [" + unit + "]" : name, name, unit, type: "text" };
}

function param(id, name, values, { unit = null, type = "text" } = {}) {
  return {
    ...column(id, name, unit),
    type,
    family: null,
    formula: false,
    values: values.map(([value, rows]) => ({ value, rows, samples: "" })),
  };
}

const VIEW = {
  info: {
    samples: 3,
    fields: [
      { ...column("C001", "Date"), value: "20260914" },
      { ...column("C009", "Sample area", "cm^2"), type: "float", value: "0.105" },
    ],
    unfilled: [column("C015", "Notes")],
  },
  steps: [
    {
      position: 1,
      step_type: "Spin Coating",
      label: "1: Spin Coating",
      material: "PbI2",
      layer: "Absorber",
      params: [
        param("C020", "Material name", [["PbI2", ALL]]),
        param("C025", "Rotation speed", [["3000", [3, 4]], ["4000", [5]]], { unit: "rpm", type: "int" }),
      ],
      unfilled: [column("C027", "Spin Delay", "s"), column("C030", "Notes")],
    },
    { position: 2, step_type: "Annealing", label: "2: Annealing", material: null, layer: null, params: [], unfilled: [column("C040", "Annealing time", "min")] },
  ],
  variations: [
    { ...param("C004", "Variation", [["a", [3]], ["b", [4]], ["c", [5]], ["d", [6]]]), step: "Experiment Info" },
    { ...param("C025", "Rotation speed", [["3000", [3, 4]], ["4000", [5]]], { unit: "rpm" }), step: "1: Spin Coating" },
  ],
};

test("the Experiment Info is the page before the steps, at position 0", () => {
  const pages = labPages(VIEW);
  assert.deepEqual(pages.map((p) => p.position), [0, 1, 2]);
  assert.deepEqual(pages.map((p) => p.title), ["Experiment Info", "1. Spin Coating", "2. Annealing"]);
});

test('a request names a step by its number and the Experiment Info as "info": there is no step 0', () => {
  const pages = labPages(VIEW);
  assert.equal(pageOf("info", pages), pages[0]);
  assert.equal(pageOf(2, pages), pages[2]);
  assert.deepEqual([0, -1, 9, "2", null].map((step) => pageOf(step, pages)), [undefined, undefined, undefined, undefined, undefined]);
  assert.deepEqual(pages.map(stepOf), ["info", 1, 2]);
  assert.deepEqual(["info", 0, 3, "x", null].map(isStepRef), [true, true, true, false, false]);
});

test("the page a step action asks for", () => {
  const go = (step) => ({ action: "step", step });
  const pages = [{ position: 0 }, { position: 1 }, { position: 2 }];
  assert.equal(pageAsked(go(2), pages, 0), 2);
  assert.equal(pageAsked(go(9), pages, 0), -1);
  assert.equal(pageAsked(go(0), pages, 1), -1); // no step 0
  assert.equal(pageAsked(go("info"), pages, 1), 0);
  assert.equal(pageAsked({ action: "next" }, pages, 2), -1);
  assert.equal(pageAsked({ action: "previous" }, pages, 2), 1);
  // the Experiment Info is no step: "previous" at step 1 goes nowhere
  assert.equal(pageAsked({ action: "previous" }, pages, 1), -1);
  assert.equal(pageAsked({ action: "previous" }, pages, 0), -1);
  assert.equal(pageAsked({ action: "next" }, pages, 0), 1);
});


test("the Experiment Info page: fields and what varies, in sheet order", () => {
  const info = labPages(VIEW)[0];
  assert.deepEqual(info.sub, ["3 samples"]);
  assert.deepEqual(info.rows, [
    { name: "Date", value: "20260914", partly: false },
    // many different texts are counted; a step's variation is not here
    { name: "Variation", value: "4 different values", partly: false },
    { name: "Sample area", value: "0.105 cm^2", partly: false },
  ]);
  assert.deepEqual(info.unfilled, ["Notes"]);
});

test("a step page names its columns as the sheet does", () => {
  const spin = labPages(VIEW)[1];
  assert.deepEqual(spin.sub, ["PbI2", "Absorber"]);
  assert.deepEqual(spin.rows, [
    { name: "Material name", value: "PbI2", partly: false },
    { name: "Rotation speed", value: "3000 / 4000 rpm", partly: false },
  ]);
  // an empty column with its unit: the user is about to say it
  assert.deepEqual(spin.unfilled, ["Spin Delay [s]", "Notes"]);
});

test("an empty step still names its columns", () => {
  const annealing = labPages(VIEW)[2];
  assert.deepEqual(annealing.sub, []);
  assert.deepEqual(annealing.rows, []);
  assert.deepEqual(annealing.unfilled, ["Annealing time [min]"]);
});

test("one sample is not '1 samples'", () => {
  const view = { ...VIEW, info: { ...VIEW.info, samples: 1 } };
  assert.deepEqual(labPages(view)[0].sub, ["1 sample"]);
});

test("a refresh keeps the step, a sheet without it starts at the first page", () => {
  const pages = labPages(VIEW);
  assert.equal(pageIndex(pages, 2), 2);
  assert.equal(pageIndex(pages, 7), 0);
  assert.equal(pageIndex(pages, undefined), 0);
});

test("what was said before, the newest first", () => {
  const notes = labNotes([
    { entry_id: "b", kind: "audio", datetime: "2026-11-25T10:05:00+00:00", text: null, status: "PENDING", transcribing: true },
    { entry_id: "a", kind: "note", datetime: "2026-11-25T10:01:00+00:00", text: "speed 3000 for all samples" },
    { entry_id: "c", kind: "audio", datetime: "2026-11-25T10:07:00+00:00", text: null, status: "FAILED" },
    { entry_id: "d", kind: "audio", datetime: "2026-11-25T10:08:00+00:00", text: null, status: "COMPLETED" },
  ]);
  assert.deepEqual(notes, [
    { id: "d", datetime: "2026-11-25T10:08:00+00:00", text: "no text", pending: true, corrected: false },
    { id: "c", datetime: "2026-11-25T10:07:00+00:00", text: "transcription failed", pending: true, corrected: false },
    { id: "b", datetime: "2026-11-25T10:05:00+00:00", text: "transcribing...", pending: true, corrected: false },
    { id: "a", datetime: "2026-11-25T10:01:00+00:00", text: "speed 3000 for all samples", pending: false, corrected: false },
  ]);
});

test("a counted column still says that some samples are empty", () => {
  const notes = param("C031", "Notes", [["a", [3]], ["b", [4]], ["c", [5]], ["d", [6]], [null, [7]]]);
  const view = { ...VIEW, steps: [{ ...VIEW.steps[0], params: [notes] }] };
  assert.deepEqual(labPages(view)[1].rows, [{ name: "Notes", value: "4 different values · some empty", partly: true }]);
});

test("the rows in one column, in two when there are many", () => {
  assert.deepEqual(rowLayout(0), { cols: 1, per: 1 });
  assert.deepEqual(rowLayout(9), { cols: 1, per: 9 });
  assert.deepEqual(rowLayout(10), { cols: 2, per: 5 });
  assert.deepEqual(rowLayout(19), { cols: 2, per: 10 });
});

test("a page carries the sheet's label of its step, the note's label in the lab view", () => {
  const pages = labPages({
    info: { samples: 2, fields: [] },
    steps: [{ position: 2, step_type: "Spin Coating", label: "2: Spin Coating", params: [] }],
    variations: [],
  });
  assert.deepEqual(pages.map((p) => p.label), ["Experiment Info", "2: Spin Coating"]);
});

test("a step's history is the notes recorded while it was shown, whatever they speak of", () => {
  const items = [
    { entry_id: "a", label: "2: Spin Coating", text: "about step 3, the speed is 4000" },
    { entry_id: "b", label: "3: Spin Coating", text: "speed 3000" },
    { entry_id: "c", label: "", text: "typed in the full view" },
    { entry_id: "d", text: "no label" },
  ];
  assert.deepEqual(notesOfStep(items, "2: Spin Coating").map((i) => i.entry_id), ["a"]);
  assert.deepEqual(notesOfStep(items, "Experiment Info"), []);
});

test("the notes that got their text since the load before", () => {
  const items = [
    { entry_id: "a", label: "2: Spin Coating", text: "said before" },
    { entry_id: "b", label: "3: Annealing", text: "new text" },
    { entry_id: "c", label: "2: Spin Coating", text: "" },
  ];
  const got = gotText(items, new Set(["a"]));
  assert.deepEqual(got.map((i) => i.entry_id), ["b"]);
  // another step's note: nothing new in the shown step
  assert.deepEqual(notesOfStep(got, "2: Spin Coating"), []);
});

test("while recording: the label, or that there is none", () => {
  assert.equal(
    recordingStepText("2: Spin Coating"),
    'Step label: "2: Spin Coating". Naming another step in your words updates that step.',
  );
  assert.equal(recordingStepText(""), "No step label: say the step in your words.");
});

test("the strip names every step by number and short name, the shown one marked; the Experiment Info has no number", () => {
  const pages = labPages(VIEW);
  const strip = stepStrip(pages, 1);
  assert.deepEqual(strip.map((s) => [s.position, s.number, s.name]), [
    [0, "", "Info"],
    [1, "1", "Spin Coating"],
    [2, "2", "Annealing"],
  ]);
  assert.deepEqual(strip.map((s) => s.current), [false, true, false]);
});

test("the sheet's words for the transcriber: step types, columns, names; no numbers, no everyday words", () => {
  const terms = sheetTerms(VIEW);
  assert.ok(terms.includes("Spin Coating"), terms);
  assert.ok(terms.includes("Annealing"), terms);
  assert.ok(terms.includes("PbI2"), terms);
  assert.ok(terms.includes("Annealing time"), terms); // the name, not the header with its unit
  assert.ok(terms.includes("Absorber"), terms);
  assert.ok(!terms.includes("Experiment Info"));
  assert.ok(terms.every((t) => /^\p{L}/u.test(t) && !/\[/.test(t)), terms);
  assert.equal(new Set(terms.map((t) => t.toLowerCase())).size, terms.length);

  const step = (params, unfilled = []) => ({
    steps: [{
      position: 1,
      step_type: "Dip",
      label: "1: Dip",
      params: params.map(([name, ...values], i) => param("C1" + i, name, values.map((v) => [v, ALL]))),
      unfilled: unfilled.map((name, i) => column("C2" + i, name)),
    }],
  });
  const of = (...args) => sheetTerms(step(...args));
  assert.deepEqual(of([["Solvent 1 name", "Ethanol", null]]), ["Solvent name"]); // the number gone; "Ethanol" needs no help
  assert.deepEqual(of([["Notes", "yes"], ["Date", "Glass"], ["Time 1", "3000"]]), []); // everyday words, numbers
  assert.deepEqual(of([["Note", "x".repeat(60)]], ["Thickness"]), ["Thickness"]); // too long for a key term
  // a varying column: each value is a word of its own, however many
  assert.deepEqual(of([["Solvent", "Chlorobenzene", "Isopropanol", "Acetone", "Toluene", "DMSO"]]), ["Chlorobenzene", "Isopropanol", "DMSO"]);
  // but one column does not use up the budget
  assert.equal(of([["Sample", ...Array.from({ length: 30 }, (_, i) => `Batch ${String.fromCharCode(65 + i)}x`)]]).length, 6);
  const many = step([], Array.from({ length: 80 }, (_, i) => `Column number ${i}`));
  assert.equal(sheetTerms(many).length, 1); // "Column number N" is one name said many ways
  const distinct = step([], Array.from({ length: 80 }, (_, i) => `Column ${String.fromCharCode(65 + (i % 26))}${Math.floor(i / 26)} name`));
  assert.equal(sheetTerms(distinct).length, 60);
  // a varying Experiment Info column counts, a step's is not told twice
  assert.deepEqual(sheetTerms({ variations: [{ ...param("C004", "Substrate type", [["Glass FTO", [3]], ["Glass ITO", [4]]]), step: "Experiment Info" }] }), ["Substrate type", "Glass FTO", "Glass ITO"]);
  assert.deepEqual(sheetTerms({}), []);
});

test("a page holds its columns' values by sheet row, the info page the samples' rows", () => {
  const view = { ...VIEW, info: { ...VIEW.info, rows: [{ row: 3, label: "1", subbatch: "0" }, { row: 4, label: 2, subbatch: "0" }] } };
  const pages = labPages(view);
  assert.deepEqual(pages[0].samples, [{ label: "1", name: "1", subbatch: "0", row: 3 }, { label: "2", name: "2", subbatch: "0", row: 4 }]);
  // a row without a label is named by its row
  const bare = { ...VIEW, info: { ...VIEW.info, rows: [{ row: 3, label: null, subbatch: null }] } };
  assert.deepEqual(labPages(bare)[0].samples, [{ label: null, name: "row 3", subbatch: null, row: 3 }]);
  // labels that restart in each subbatch are named with it
  const twice = { ...VIEW, info: { ...VIEW.info, rows: [{ row: 3, label: "1", subbatch: "0" }, { row: 4, label: "1", subbatch: "1" }] } };
  assert.deepEqual(labPages(twice)[0].samples.map((s) => s.name), ["1 of subbatch 0", "1 of subbatch 1"]);
  assert.deepEqual(pages[1].cells["Rotation speed"], { unit: "rpm", type: "int", values: [{ value: "3000", rows: [3, 4] }, { value: "4000", rows: [5] }] });
  // an Experiment Info field is one value for every sample
  assert.deepEqual(pages[0].cells["Date"], { unit: null, type: "text", values: [{ value: "20260914", rows: null }] });
});

test("the sheet's column names, each once: Experiment Info, its variations, every step", () => {
  assert.deepEqual(sheetHeaders(VIEW).sort(), [
    "Annealing time", "Date", "Material name", "Notes", "Rotation speed", "Sample area", "Spin Delay", "Variation",
  ]);
  assert.deepEqual(sheetHeaders({}), []);
});
