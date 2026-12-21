import assert from "node:assert/strict";
import { test } from "node:test";

import {
  batchAbout, batchMatches, batchText, fieldKey, formatDay, madeText, metaLines, originText, renameChoice, withRenamed,
} from "../../src/sand/apis/static/sheet-header-logic.js";

function field(name, value, unit = null) {
  return { column_id: "C000", header: unit ? name + " [" + unit + "]" : name, name, unit, type: "text", value };
}

// the real sheet's Experiment Info, as the sheet view lists it
const INFO = {
  samples: 42,
  subbatches: ["0"],
  fields: [
    field("Date", "20260914"),
    field("Project_Name", "JoDa"),
    field("Batch", "275nmPbI2"),
    field("Sample dimension", "16x16"),
    field("Sample area", "0.105", "cm^2"),
    field("Number of pixels", "4"),
    field("Pixel area", "0.105"),
    field("Number of junctions", "1"),
    field("Substrate material", "Glass"),
    field("Substrate conductive layer", "ITO"),
  ],
};

test("the header's line tells the batch from the others; the substrate is the overview's line", () => {
  assert.deepEqual(metaLines(INFO), {
    main: ["JoDa", "14 Sep 2026", "42 samples"],
    substrate: ["Glass / ITO", "16x16", "4 pixels", "batch 275nmPbI2", "sample area 0.105 cm^2", "pixel area 0.105", "number of junctions 1"],
  });
});

test("a sheet with fewer fields gets a shorter line, nothing invented", () => {
  assert.deepEqual(metaLines({ samples: 1, subbatches: [], fields: [field("Batch", "B1")] }), {
    main: ["1 sample"],
    substrate: ["batch B1"],
  });
  assert.deepEqual(metaLines({ samples: 12, subbatches: ["0", "1"], fields: [] }).main, [
    "12 samples in 2 subbatches",
  ]);
  // only one of the substrate pair
  assert.deepEqual(metaLines({ samples: 3, fields: [field("Substrate material", "Glass")] }).substrate, ["Glass"]);
  assert.deepEqual(metaLines({}), { main: [], substrate: [] });
});

test("a blank cell is no value, and two columns with the same words both show", () => {
  const info = {
    samples: 2,
    fields: [
      field("Substrate material", ""),
      field("Substrate conductive layer", "ITO"),
      field("Batch", "B1"),
      field("batch", "B2"),
    ],
  };
  assert.deepEqual(metaLines(info), { main: ["2 samples"], substrate: ["ITO", "batch B1", "batch B2"] });
});

test("a field's key is its words", () => {
  assert.equal(fieldKey("Substrate conductive layer"), "substrate_conductive_layer");
  assert.equal(fieldKey("Project_Name"), "project_name");
  assert.equal(fieldKey(" Sample area "), "sample_area");
});

test("days as the sheet writes them, or ISO, read as days", () => {
  assert.equal(formatDay("20260914"), "14 Sep 2026");
  assert.equal(formatDay("2025-01-01"), "1 Jan 2025");
  assert.equal(formatDay("2025-01-01T10:00:00"), "1 Jan 2025");
  // not a day: left as it is
  assert.equal(formatDay("20261350"), "20261350");
  assert.equal(formatDay("yesterday"), "yesterday");
  assert.equal(formatDay(null), "");
});

test("when a draft was made, briefly", () => {
  // midday instants: the same day in every zone the tests run in
  const now = new Date(2026, 10, 6, 12);
  assert.equal(madeText("2026-11-02T12:00:00+00:00", now), "made 2 Nov");
  assert.equal(madeText("2025-12-24T12:00:00+00:00", now), "made 24 Dec 2025");
  assert.equal(madeText(null, now), "");
  assert.equal(madeText("not a time", now), "");
});

test("a rename sends the name single-spaced, keeps an unchanged one, refuses a blank", () => {
  assert.deepEqual(renameChoice("batch 7", "  batch   8 "), { action: "rename", name: "batch 8" });
  assert.deepEqual(renameChoice("batch 7", " batch 7\n"), { action: "keep", name: "batch 7" });
  assert.deepEqual(renameChoice("batch 7", "   "), { action: "refuse", name: "" });
  assert.deepEqual(renameChoice(undefined, ""), { action: "refuse", name: "" });
  assert.deepEqual(renameChoice(undefined, "batch 7"), { action: "rename", name: "batch 7" });
});

test("the renamed sheet keeps its place in the list and what the response left out", () => {
  const list = [
    { entry_id: "e2", upload_id: "u2", name: "new", created: "2026-11-02T10:00:00Z" },
    { entry_id: "e1", upload_id: "u1", name: "old", created: "2026-11-01T10:00:00Z" },
  ];
  const renamed = { entry_id: "e1", upload_id: "u1", name: "older", created: null, entry_url: "http://n/u1/e1" };
  assert.deepEqual(withRenamed(list, renamed), [
    list[0],
    { entry_id: "e1", upload_id: "u1", name: "older", created: "2026-11-01T10:00:00Z", entry_url: "http://n/u1/e1" },
  ]);
  assert.notEqual(withRenamed(list, renamed)[1], list[1]); // a new object, the list is not mutated
  assert.equal(list[1].name, "old");
});

test("a batch in NOMAD is told by its samples, what varies and state", () => {
  const read = { state: "read", samples: 43, created: "2026-09-14T10:00:00", published: false };
  assert.equal(batchText(read), "43 samples · not published");
  assert.equal(batchText({ ...read, samples: 1, published: true }), "1 sample · published");
  assert.equal(batchText(read, ["substrate T", "deposition time"]),
    "43 samples · varies: substrate T, deposition time · not published");
  assert.equal(batchText(read, ["a", "b", "c", "d", "e"]),
    "43 samples · varies: a, b, c, +2 more · not published");
  // two sheets in one upload: whose samples is not known
  assert.equal(batchText({ ...read, samples: null }), "not published");
  assert.equal(batchText({ ...read, state: "reading", samples: 0 }),
    "being read by NOMAD · not published");
  assert.equal(batchText({ ...read, state: "failed" }), "NOMAD could not read this Excel");
});

test("a batch is told apart by its project, its batch column and its stack", () => {
  const info = { fields: [field("Project_Name", "Stability series"), field("Batch", "275nmPbI2"), field("Date", "20260914")] };
  assert.equal(batchAbout(info, "ITO / PbI2 / Ag"), "Stability series · 275nmPbI2 · ITO / PbI2 / Ag");
  assert.equal(batchAbout({ fields: [field("Batch", "")] }, "ITO / Ag"), "ITO / Ag");
  assert.equal(batchAbout(undefined, ""), "");
});

test("a batch names its NOMAD project, unless it only repeats the batch", () => {
  const batch = { name: "KIT_B2_0", samples: 42, published: true, state: "read" };
  assert.equal(
    batchText({ ...batch, project: "Stability series" }),
    "NOMAD project: Stability series · 42 samples · published",
  );
  assert.equal(batchText({ ...batch, project: "KIT_B2_0.xlsx" }), "42 samples · published");
  assert.equal(batchText({ ...batch, project: "kit_b2_0.XLSX" }), "42 samples · published");
  assert.equal(batchText({ ...batch, project: "KIT_B2_0.zip" }), "42 samples · published");
  assert.equal(batchText({ ...batch, project: "" }), "42 samples · published");
  assert.equal(
    batchText({ ...batch, project: "Stability series", state: "failed" }),
    "NOMAD project: Stability series · NOMAD could not read this Excel",
  );
});

test("the header says the batch and project a draft started from", () => {
  assert.equal(
    originText({ name: "KIT_B2_0", project: "Stability series" }),
    "Started from batch KIT_B2_0 (NOMAD project Stability series)",
  );
  assert.equal(originText({ name: "tiny_sheet", project: "tiny_sheet.xlsx" }), "Started from batch tiny_sheet");
  assert.equal(originText({ name: "tiny_sheet" }), "Started from batch tiny_sheet");
});

test("a batch is found by every word searched for, in any order and case", () => {
  const row = "KIT_S_20250802_B2_0 Stability series · ITO / PbI2 / C60 NOMAD project: Stability Aug";
  assert.equal(batchMatches(row, "pbi2 b2"), true);
  assert.equal(batchMatches(row, "  "), true);
  assert.equal(batchMatches(row, "stability nio"), false);
});
