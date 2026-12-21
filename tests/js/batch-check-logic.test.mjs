import assert from "node:assert/strict";
import { test } from "node:test";

import {
  checkHeading, checkToKeep, differenceLine, differenceRow, failedCheck, originCheckText, valueText,
} from "../../src/sand/apis/static/batch-check-logic.js";

const differs = {
  kind: "differs", entry: "Step 1 cleaning", field: "cleaning 1 · time [minute]", excel: 15.0, nomad: 100,
};

test("values: numbers as they are, text quoted, a long section cut", () => {
  assert.equal(valueText(15), "15");
  assert.equal(valueText(false), "false");
  assert.equal(valueText("N2"), '"N2"');
  assert.equal(valueText(null), "not set");
  assert.equal(valueText(undefined), "not set");
  const long = valueText({ name: "x".repeat(100) });
  assert.equal(long.length, 60);
  assert.ok(long.endsWith("…"));
});

test("one line per difference", () => {
  assert.equal(differenceLine(differs), "Step 1 cleaning: cleaning 1 · time [minute] — Excel 15, NOMAD 100");
  assert.equal(
    differenceLine({ kind: "only_in_nomad", entry: "Sample A_1", field: "description", nomad: "hazy" }),
    'Sample A_1: description — only in NOMAD, "hazy"',
  );
  assert.equal(
    differenceLine({ kind: "differs", entry: "Sample A_1", field: "description", excel: "x", nomad: null }),
    'Sample A_1: description — Excel "x", NOMAD not set',
  );
  assert.equal(
    differenceLine({ kind: "entry_only_in_nomad", entry: "Step 3, spin coating PbI2", field: "" }),
    "Step 3 spin coating PbI2 — in NOMAD, not made from this Excel",
  );
  assert.equal(
    differenceLine({ kind: "entry_missing", entry: "Sample A_2", field: "" }),
    "Sample A_2 — made from this Excel, not in NOMAD",
  );
  assert.equal(
    differenceLine({ kind: "entry_unreadable", entry: "Sample A_2", field: "" }),
    "Sample A_2 — its file in NOMAD can't be read",
  );
});

test("a check kept with an older draft reads as the new labels", () => {
  const old = {
    kind: "differs", entry: "Step 1, cleaning", field: "cleaning 1, time [minute]",
    path: "cleaning[0].time", excel: 15, nomad: 100,
  };
  assert.equal(differenceRow(old).entry, "Step 1 cleaning");
  assert.equal(differenceRow(old).field, "cleaning 1 · time [minute]");
  const nested = { ...old, path: "solvent_mix[1].solute_name", field: "solvent mix 2, solute name" };
  assert.equal(differenceRow(nested).field, "solvent mix 2 · solute name");
});

test("the heading says what the check found, and that the Excel's values are copied", () => {
  assert.equal(checkHeading(null), "Checking NOMAD against this Excel...");
  assert.equal(checkHeading({ checked: true, differences: [] }), "NOMAD matches this Excel.");
  assert.equal(
    checkHeading({ checked: true, differences: [differs] }),
    "NOMAD differs from this Excel in 1 place. The draft uses the Excel's values.",
  );
  assert.equal(
    checkHeading({ checked: true, differences: [differs, differs] }),
    "NOMAD differs from this Excel in 2 places. The draft uses the Excel's values.",
  );
  assert.equal(
    checkHeading({ checked: false, reason: "the lab's parser could not read this Excel", differences: [] }),
    "Not checked: the lab's parser could not read this Excel. The draft uses the Excel's values.",
  );
});

test("the copy's origin line says what was shown", () => {
  assert.equal(originCheckText(null), "");
  assert.equal(originCheckText({ checked: true, differences: [] }), "The Excel and the NOMAD entries matched (when copied)");
  assert.equal(originCheckText({ checked: true, differences: [differs, differs] }), "2 discrepancies between the Excel and the NOMAD entries (when copied)");
  assert.equal(
    originCheckText({ checked: false, reason: "the lab's parser could not read this Excel", differences: [] }),
    "Not checked against NOMAD: the lab's parser could not read this Excel",
  );
});

test("a copy made before the check answered keeps that it was not checked", () => {
  const shown = { checked: true, reason: null, differences: [differs] };
  assert.equal(checkToKeep(shown), shown);
  assert.deepEqual(checkToKeep(null), {
    checked: false, reason: "copied before the check finished", differences: [],
  });
});

test("a check NOMAD failed says why, or at least its status", () => {
  assert.deepEqual(failedCheck("upload not found", 404), {
    checked: false, reason: "upload not found", differences: [],
  });
  // an HTML error page over HTTP/2 has no status text
  assert.equal(failedCheck("", 502).reason, "NOMAD answered 502");
});

test("a difference as a table row: where, and the two sides", () => {
  assert.deepEqual(differenceRow(differs), {
    entry: "Step 1 cleaning", field: "cleaning 1 · time [minute]",
    excel: "15", nomad: "100", full: "Excel: 15\nNOMAD: 100",
  });
  const missing = differenceRow({ kind: "entry_missing", entry: "Sample 3", field: "" });
  assert.equal(missing.excel, "makes the entry");
  assert.equal(missing.nomad, "no such entry");
  assert.equal(missing.full, "");
  const long = "x".repeat(80);
  assert.equal(differenceRow({ ...differs, nomad: long }).full, "Excel: 15\nNOMAD: " + long);
});

test("one discrepancy is counted in the singular", () => {
  assert.equal(
    originCheckText({ checked: true, differences: [differs] }),
    "1 discrepancy between the Excel and the NOMAD entries (when copied)",
  );
});
