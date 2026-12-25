import assert from "node:assert/strict";
import test from "node:test";

import { FOLLOW_UP_MS, HOLD_MS, decideHoldExpired, decidePiece, newState, pageAsked } from "../../src/sand/apis/static/assistant/decide-logic.js";

const PAGES = [
  { position: 0, label: "Experiment Info", title: "Experiment Info", sub: [], rows: [{ name: "Batch", value: "b" }], unfilled: [] },
  { position: 2, label: "2: Spin Coating", title: "2. Spin Coating", sub: [], rows: [{ name: "Rotation speed [rpm]", value: "3000 rpm" }, { name: "Annealing temperature [°C]", value: "100 °C" }], unfilled: [] },
  { position: 3, label: "3: Evaporation", title: "3. Evaporation", sub: [], rows: [{ name: "Material name 1", value: "PbI2" }], unfilled: [] },
];

// a host that records; the shown step does not move (the browser's does)
function recorder(index = 1) {
  const taken = [];
  const skipped = [];
  return {
    taken,
    skipped,
    host: {
      shown: () => ({ pages: PAGES, index }),
      take: (words, request, why, sure) => taken.push({ words, kind: request.kind, step: request.step, column: request.column, why, sure }),
      skip: (words, request, why) => skipped.push({ words, kind: request.kind, why }),
    },
  };
}

test("a request cut by a pause waits for its rest and is parsed once, whole", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi, sand. I want to know", 1000, host);
  assert.deepEqual(taken, []);
  assert.ok(state.held);
  decidePiece(state, "the material name in step 3.", 3000, host);
  assert.equal(taken.length, 1);
  assert.equal(taken[0].kind, "query");
  assert.equal(taken[0].step, 3);
  assert.equal(taken[0].column, "Material name 1");
  assert.match(taken[0].why, /joined/);
  assert.equal(state.held, null);
  assert.deepEqual(skipped, []);
});

test("nothing follows: the held words are what they were, the sorry line", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decideHoldExpired(state, 1000 + HOLD_MS, host);
  assert.equal(taken.length, 1);
  assert.equal(taken[0].kind, "unknown");
  assert.equal(taken[0].why, "held, nothing followed");
  // the sorry line opened the follow-up window
  assert.equal(state.followUpUntil, 1000 + HOLD_MS + FOLLOW_UP_MS);
});

test("the rest comes too late, or with its own wake word: the held words stand alone", () => {
  let { taken, host } = recorder();
  let state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "what is the rotation speed", 1000 + HOLD_MS + 1, host);
  // held → sorry (opens the window) → the late piece is a follow-up
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unknown", "held, something else followed"], ["query", "follow-up window"]]);

  ({ taken, host } = recorder());
  state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "Hi sand, next step.", 2000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unknown", "held, something else followed"], ["action", "wake word"]]);
});

test("a request the grammar understands is answered at once, not joined with dictation", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is empty?", 1000, host);
  assert.equal(state.held, null);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["query", "wake word"]]);
  // dictation right after: not part of the request, and no request itself
  decidePiece(state, "rotation speed 4000 for all samples", 2000, host);
  assert.equal(taken.length, 1);
  decidePiece(state, "Hi sand, what is the current step?", 30000, host);
  assert.equal(state.held, null);
  assert.equal(taken.length, 2);
  // understood, but cut on a word no request ends on: the rest is waited for
  decidePiece(state, "Hi sand, what is empty in", 60000, host);
  assert.ok(state.held);
  decidePiece(state, "step 3", 61000, host);
  assert.deepEqual([taken[2].kind, taken[2].step], ["query", 3]);
});

test("a complete request is not held; only the last request of a piece can be", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, go to step 3.", 1000, host);
  assert.equal(state.held, null);
  assert.equal(taken[0].kind, "action");
  decidePiece(state, "Hi sand, what is the. Hi sand, what is the rotation speed in step 2?", 2000, host);
  assert.equal(state.held, null);
  assert.deepEqual(taken.slice(1).map((t) => t.kind), ["unknown", "query"]);
});

test("only words that start a request are held; other unknown words get their answer at once", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, hmm.", 1000, host);
  assert.equal(state.held, null);
  assert.equal(taken[0].kind, "unknown"); // the sorry line, now
  // the dictation after it stays dictation (the follow-up guard)
  decidePiece(state, "rotation speed 3000 for all samples.", 2000, host);
  assert.equal(taken.length, 1);
  assert.equal(skipped.length, 1);
  decidePiece(state, "Hi sand, what is the boiling point of ethanol?", 3000, host);
  assert.equal(state.held, null);
  assert.equal(taken[1].kind, "unknown");
});

test("the rest comes in two pieces: held on while it still only starts a request", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "the", 2000, host);
  assert.equal(state.held.words, "I want to know the");
  assert.equal(state.held.at, 1000); // the wait counts from the first piece
  decidePiece(state, "rotation speed in step 2", 3000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.column]), [["query", "Rotation speed [rpm]"]]);
});

test("an unsure wake word with no request stays silent, held or not", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hey Sam, pass me", 1000, host);
  decidePiece(state, "the pipette.", 2000, host);
  decidePiece(state, "Hey Sam, what is the", 3000, host);
  decidePiece(state, "time, do you think?", 4000, host);
  assert.deepEqual(taken, []);
  assert.deepEqual(skipped.map((s) => s.words), ["pass me", "what is the time, do you think?"]);
});

test("the follow-up window: a plain request without the wake word, in time", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is the annealing temperature?", 1000, host);
  decidePiece(state, "annealing temperature in step 2", 5000, host);
  decidePiece(state, "rotation speed 4000 for all samples", 6000, host);
  decidePiece(state, "go to step 3", 5000 + FOLLOW_UP_MS + 1, host); // the follow-up at 5000 re-armed the window
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["query", "wake word"], ["query", "follow-up window"]]);
  assert.deepEqual(skipped.map((s) => s.why), ["follow-up window: not a plain request"]);
});

test("the stop command is nobody's follow-up and joins nothing", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "Hey sand, stop recording.", 2000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unknown", "held, something else followed"]]);
});

test("the page a step action asks for, or none", () => {
  const step = (n) => ({ kind: "action", action: "step", step: n });
  assert.equal(pageAsked(step(3), PAGES, 0), 2);
  assert.equal(pageAsked(step(1), PAGES, 0), -1); // the sheet has no step 1
  assert.equal(pageAsked({ kind: "action", action: "next" }, PAGES, 1), 2);
  assert.equal(pageAsked({ kind: "action", action: "next" }, PAGES, 2), -1);
  assert.equal(pageAsked({ kind: "action", action: "previous" }, PAGES, 1), 0);
  assert.equal(pageAsked({ kind: "action", action: "previous" }, PAGES, 0), -1);
  assert.equal(pageAsked({ kind: "action", action: "start_note" }, PAGES, 1), -1);
});
