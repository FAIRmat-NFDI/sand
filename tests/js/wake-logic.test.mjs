import assert from "node:assert/strict";
import { test } from "node:test";

import { called } from "../../src/sand/apis/static/assistant/wake-logic.js";

const NOBODY = { words: null, sure: false, named: false, pending: false };
const sand = (words) => ({ words, sure: true, named: true, pending: false });

test("the words after the wake word, as the transcriber writes them", () => {
  assert.deepEqual(called("Hi, Sand. Go to step 5."), sand("Go to step 5."));
  assert.deepEqual(called("spin coating at 3000 rpm hey sand what is empty in step 4"), sand("what is empty in step 4"));
  assert.deepEqual(called("HI SAND NEXT STEP"), sand("NEXT STEP"));
  // a second call in the piece is part of the words: the reader names both requests
  assert.deepEqual(called("Hi Sand, go to step 3. Hi Sand, what is empty?"), sand("go to step 3. Hi Sand, what is empty?"));
});

test("heard as a name or another word: named, not sure", () => {
  assert.deepEqual(called("Hey Sam, next step"), { words: "Hey Sam, next step", sure: false, named: true, pending: false });
  assert.deepEqual(called("hello send step three please"), { words: "hello send step three please", sure: false, named: true, pending: false });
});

test("a greeting and any word may be the call misheard: the reader decides", () => {
  assert.deepEqual(called("Okay. Hi, son. What's the material in step four?"), { words: "Hi, son. What's the material in step four?", sure: false, named: false, pending: false });
  assert.deepEqual(called("High sand, go to step two."), { words: "High sand, go to step two.", sure: false, named: false, pending: false });
  assert.deepEqual(called("The speed is 4000. Hi, son. Go to step five."), { words: "Hi, son. Go to step five.", sure: false, named: false, pending: false });
});

test("no call: nothing, the piece is just the note", () => {
  assert.deepEqual(called("go back to the previous sample and add 80 microlitres"), NOBODY);
  assert.deepEqual(called("the sand was dry"), NOBODY);
  assert.deepEqual(called("the humidity was high"), NOBODY);
  // a greeting word inside a sentence calls nobody
  assert.deepEqual(called("Anneal at high temperature for ten minutes."), NOBODY);
  assert.deepEqual(called("The humidity was high, 45 percent."), NOBODY);
  assert.deepEqual(called("we say hi sandwich"), NOBODY);
  assert.deepEqual(called(""), NOBODY);
});

test("the piece ends on the wake word: the next piece is the request", () => {
  assert.deepEqual(called("spin coating done. Hi, Sand."), { ...NOBODY, pending: "sure" });
  assert.deepEqual(called("hey sam"), { ...NOBODY, pending: "unsure" });
  assert.deepEqual(called("Go to step 5.", "sure"), sand("Go to step 5."));
  assert.deepEqual(called("Go to step 5.", "unsure"), { words: "Go to step 5.", sure: false, named: true, pending: false });
  // called again and nothing else: still waiting
  assert.deepEqual(called("Hi, Sand.", "sure"), { ...NOBODY, pending: "sure" });
  assert.deepEqual(called("Hi, Sand. What is empty?", "sure"), sand("Hi, Sand. What is empty?"));
});

test("the stop command is not a request, split by a pause or not", () => {
  assert.deepEqual(called("Hey Sand, stop recording."), NOBODY);
  assert.deepEqual(called("Stop recording.", "sure"), NOBODY);
});
