import assert from "node:assert/strict";
import { test } from "node:test";

import { requestsIn } from "../../src/sand/apis/static/assistant/wake-logic.js";

test("the words after the wake word, as the transcriber writes them", () => {
  assert.deepEqual(requestsIn("Hi, Sand. Go to step 5."), { requests: ["Go to step 5."], pending: false });
  assert.deepEqual(requestsIn("spin coating at 3000 rpm hey sand what is empty in step 4"), {
    requests: ["what is empty in step 4"],
    pending: false,
  });
  assert.deepEqual(requestsIn("Hey Sam, next step"), { requests: ["next step"], pending: false });
  assert.deepEqual(requestsIn("hello send step three please"), { requests: ["step three please"], pending: false });
});

test("no wake word: nothing, the piece is just the note", () => {
  assert.deepEqual(requestsIn("go back to the previous sample and add 80 microlitres"), { requests: [], pending: false });
  assert.deepEqual(requestsIn("the sand was dry"), { requests: [], pending: false });
  assert.deepEqual(requestsIn(""), { requests: [], pending: false });
});

test("a pause right after the wake word: the next piece is the request", () => {
  const first = requestsIn("okay then, hi sand.");
  assert.deepEqual(first, { requests: [], pending: true });
  assert.deepEqual(requestsIn("go to step two", first.pending), { requests: ["go to step two"], pending: false });
  // the user said the wake word again instead: only the new one counts
  assert.deepEqual(requestsIn("hi sand step two", true), { requests: ["step two"], pending: false });
  assert.deepEqual(requestsIn("hi sand", true), { requests: [], pending: true });
  assert.deepEqual(requestsIn("step two hi sand what is empty", true), { requests: ["step two", "what is empty"], pending: false });
});

test("two requests in one piece", () => {
  assert.deepEqual(requestsIn("hi sand go to step 5 hi sand what is empty"), {
    requests: ["go to step 5", "what is empty"],
    pending: false,
  });
});

test("the stop command is left to the recording", () => {
  assert.deepEqual(requestsIn("Hey sand, stop recording."), { requests: [], pending: false });
  assert.deepEqual(requestsIn("hey sand stop the recording please"), { requests: [], pending: false });
});

test("sand inside a word is no wake word", () => {
  assert.deepEqual(requestsIn("hey sandpaper the edge"), { requests: [], pending: false });
});
