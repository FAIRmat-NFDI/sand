import assert from "node:assert/strict";
import { test } from "node:test";

import { fieldsToSend, pickerDay, sheetDay, startValue } from "../../src/sand/apis/static/copy-dialog-logic.js";

const FIELDS = [
  { header: "Date", values: ["20250101"], editable: true },
  { header: "Project_Name", values: ["Synth"], editable: true },
  { header: "Batch", values: ["B1"], editable: true },
  { header: "Subbatch", values: ["0", "1"], editable: false, why_kept: "the samples differ" },
];
const TODAY = new Date(2026, 11, 1);

test("the date is today's, the others the batch's", () => {
  assert.deepEqual(FIELDS.map((f) => startValue(f, TODAY)), ["2026-12-01", "Synth", "B1", "0, 1"]);
  // kept for another reason than differing samples: its value as it is
  assert.equal(startValue({ header: "Date", values: ["20250101"], editable: false }, TODAY), "20250101");
  assert.equal(startValue({ header: "Batch", values: ["", "B1"], editable: false }, TODAY), "empty, B1");
});

test("the day as the picker and the sheet write it", () => {
  assert.equal(pickerDay(TODAY), "2026-12-01");
  assert.equal(sheetDay("2026-12-01"), "20261201");
});

test("only the fields changed are sent, never one that varies", () => {
  const entered = { Date: "2026-12-01", Project_Name: " Synth ", Batch: "B2", Subbatch: "2" };
  assert.deepEqual(fieldsToSend(FIELDS, entered), { Date: "20261201", Batch: "B2" });
  assert.deepEqual(fieldsToSend(FIELDS, { Date: "2025-01-01" }), {});
});
