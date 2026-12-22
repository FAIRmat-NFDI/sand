import assert from "node:assert/strict";
import { test } from "node:test";

import { requestsIn } from "../../src/sand/apis/static/assistant/wake-logic.js";

const none = { requests: [], pending: false };
const sure = (...words) => words.map((w) => ({ words: w, sure: true }));

test("the words after the wake word, as the transcriber writes them", () => {
  assert.deepEqual(requestsIn("Hi, Sand. Go to step 5."), { requests: sure("Go to step 5."), pending: false });
  assert.deepEqual(requestsIn("spin coating at 3000 rpm hey sand what is empty in step 4"), {
    requests: sure("what is empty in step 4"),
    pending: false,
  });
  assert.deepEqual(requestsIn("Hey Sand, 3rd step"), { requests: sure("3rd step"), pending: false });
  assert.deepEqual(requestsIn("HI SAND NEXT STEP"), { requests: sure("NEXT STEP"), pending: false });
});

test("heard as a name or another word: the request is not sure", () => {
  assert.deepEqual(requestsIn("Hey Sam, next step"), { requests: [{ words: "next step", sure: false }], pending: false });
  assert.deepEqual(requestsIn("hello send step three please"), { requests: [{ words: "step three please", sure: false }], pending: false });
  assert.deepEqual(requestsIn("hey sandy"), { requests: [], pending: "sure" });
  assert.deepEqual(requestsIn("hey sam"), { requests: [], pending: "unsure" });
});

test("no wake word: nothing, the piece is just the note", () => {
  assert.deepEqual(requestsIn("go back to the previous sample and add 80 microlitres"), none);
  assert.deepEqual(requestsIn("the sand was dry"), none);
  assert.deepEqual(requestsIn("hey sandpaper the edge"), none);
  assert.deepEqual(requestsIn(""), none);
});

test("a pause right after the wake word: the next piece is the request", () => {
  const first = requestsIn("okay then, hi sand.");
  assert.deepEqual(first, { requests: [], pending: "sure" });
  assert.deepEqual(requestsIn("go to step two", first.pending), { requests: sure("go to step two"), pending: false });
  assert.deepEqual(requestsIn("next step", "unsure"), { requests: [{ words: "next step", sure: false }], pending: false });
  // the user said the wake word again instead: only the new one counts
  assert.deepEqual(requestsIn("hi sand step two", "sure"), { requests: sure("step two"), pending: false });
  assert.deepEqual(requestsIn("hi sand", "sure"), { requests: [], pending: "sure" });
  assert.deepEqual(requestsIn("step two hi sand what is empty", "sure"), { requests: sure("step two", "what is empty"), pending: false });
});

test("two wake words in one piece", () => {
  assert.deepEqual(requestsIn("hi sand go to step 5 hi sand what is empty"), { requests: sure("go to step 5", "what is empty"), pending: false });
  assert.deepEqual(requestsIn("hey sand hey sand"), { requests: [], pending: "sure" });
});

test("the stop command is left to the recording, split by a pause or not", () => {
  assert.deepEqual(requestsIn("Hey sand, stop recording."), none);
  assert.deepEqual(requestsIn("hey sand stop the recording please"), none);
  assert.deepEqual(requestsIn("Stop recording.", "sure"), none);
  assert.deepEqual(requestsIn("please stop recording", "unsure"), none);
});
