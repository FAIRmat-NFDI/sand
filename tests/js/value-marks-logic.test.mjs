// The numbers and units of a text, on the examples the server's reader
// is tested with too (tests/shared/value_marks.json,
// tests/sheet_edit/test_value_marks.py).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  LAB_SPEECH, NOT_UNITS, SINGLE_LETTERS, UNITS, valueMarks, valueParts,
} from "../../src/sand/apis/static/value-marks-logic.js";

const file = new URL("../shared/value_marks.json", import.meta.url);
const shared = JSON.parse(readFileSync(file, "utf8"));

const marked = (text, headers) => valueMarks(text, headers).map((m) => [text.slice(m.from, m.to), m.kind]);

for (const { text, headers = [], marks } of shared.cases) {
  test("marks as the examples say: " + text, () => {
    assert.deepEqual(valueMarks(text, headers), marks);
  });
}

test("the unit spellings are the ones the server is tested with", () => {
  assert.deepEqual([...UNITS], shared.units);
  assert.deepEqual([...LAB_SPEECH], shared.lab_speech);
  assert.deepEqual([...NOT_UNITS], shared.not_units);
  assert.deepEqual([...SINGLE_LETTERS], shared.single_letters);
});

test("a number in words is one mark, with its unit", () => {
  assert.deepEqual(marked("speed is four thousand five hundred rpm"), [["four thousand five hundred rpm", "value"]]);
  assert.deepEqual(marked("forty seconds, 40 seconds"), [["forty seconds", "value"], ["40 seconds", "value"]]);
});

// the server does not guess a misspelt number word, so it is not shown as read
test("a misspelt number word stays plain", () => {
  assert.deepEqual(marked("fourty seconds"), []);
});

test("a unit the list does not know stays plain, its number is marked", () => {
  assert.deepEqual(marked("the speed was 1,000 rpi"), [["1,000", "value"]]);
});

test("a word that is also a unit spelling is not one", () => {
  assert.deepEqual(marked("I waited 5 in the room at 3 as a test"), [["5", "value"], ["3", "value"]]);
});

test("a step, samples and a subbatch are labels; their list ends at other words", () => {
  assert.deepEqual(marked("step 3: samples 1, 3 and 7 to 9, speed 4000"), [
    ["3", "label"], ["1", "label"], ["3", "label"], ["7", "label"], ["9", "label"], ["4000", "value"],
  ]);
  // one step, not a list of them
  assert.deepEqual(marked("step 3, 4000"), [["3", "label"], ["4000", "value"]]);
});

test("a number with a unit is a value, also after a sample", () => {
  assert.deepEqual(marked("sample 3 100 µl"), [["3", "label"], ["100 µl", "value"]]);
});

test("the number in a column's name is a label only with the sheet's headers", () => {
  const headers = ["Solvent 2 volume [uL]", "Rotation speed [rpm]"];
  assert.deepEqual(marked("solvent 2 volume is 2", headers), [["2", "label"], ["2", "value"]]);
  assert.deepEqual(marked("solvent 2 volume is 2"), [["2", "value"], ["2", "value"]]);
  // 3 is no number of these headers
  assert.deepEqual(marked("solvent 3", headers), [["3", "value"]]);
});

test("the number in a column's name may be said as a word", () => {
  const headers = ["Solvent 2 volume [uL]"];
  assert.deepEqual(marked("solvent two volume is 100", headers), [["two", "label"], ["100", "value"]]);
  assert.deepEqual(marked("solvent two volume is two", headers), [["two", "label"], ["two", "value"]]);
});

test("a column's number is a label only right next to the column's word", () => {
  const headers = ["Solvent 2 volume [uL]"];
  // 'solvent' is across a clause boundary
  assert.deepEqual(marked("speed 2; solvent 2 volume 100", headers), [["2", "value"], ["2", "label"], ["100", "value"]]);
  assert.deepEqual(marked("solvent 2: 2", headers), [["2", "label"], ["2", "value"]]);
});

test("a digit inside a word is no number", () => {
  assert.deepEqual(marked("Me-4PACz in PbI2, the 2nd layer"), []);
});

test("the words still being spoken are read as far as they go", () => {
  assert.deepEqual(marked("four"), [["four", "value"]]);
  assert.deepEqual(marked("four thousand"), [["four thousand", "value"]]);
  assert.deepEqual(marked("four thousand r"), [["four thousand", "value"]]);
  assert.deepEqual(marked(""), []);
});

test("the text is cut at its marks, every character kept", () => {
  const text = "step 3, speed is four thousand rpm.";
  const parts = valueParts(text);
  assert.deepEqual(parts, [
    { text: "step ", kind: "" },
    { text: "3", kind: "label" },
    { text: ", speed is ", kind: "" },
    { text: "four thousand rpm", kind: "value" },
    { text: ".", kind: "" },
  ]);
  assert.equal(parts.map((p) => p.text).join(""), text);
  assert.deepEqual(valueParts("no number"), [{ text: "no number", kind: "" }]);
  assert.deepEqual(valueParts(""), []);
});
