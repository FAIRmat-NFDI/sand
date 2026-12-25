import assert from "node:assert/strict";
import test from "node:test";

import { FOLLOW_UP_MS, HOLD_MS, MAX_HOLD_MS, SETTLE_MS, decideHoldExpired, decidePiece, decideSpeaking, holdDue, newState, pageAsked } from "../../src/sand/apis/static/assistant/decide-logic.js";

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
  // a question: its silence is waited for, then it is answered whole
  assert.deepEqual(taken, []);
  assert.equal(holdDue(state), 3000 + SETTLE_MS);
  decideHoldExpired(state, holdDue(state), host);
  assert.equal(taken.length, 1);
  assert.equal(taken[0].kind, "query");
  assert.equal(taken[0].step, 3);
  assert.equal(taken[0].column, "Material name 1");
  assert.equal(taken[0].why, "held, nothing followed");
  assert.equal(state.held, null);
  assert.deepEqual(skipped, []);
});

test("a question in many pieces: held through them, answered after the silence", () => {
  const { taken, host } = recorder();
  const state = newState();
  // what the transcriber made of "what's the material name in step 9, spin coating"
  const pages = [...PAGES, { position: 9, label: "9: Spin Coating", title: "9. Spin Coating", sub: [], rows: [{ name: "Material name 1", value: "PCBM" }], unfilled: [] }];
  host.shown = () => ({ pages, index: 1 });
  decidePiece(state, "Hi, sand. What", 1000, host);
  assert.ok(state.held.unfinished); // "what" alone is a start, not "what is here?"
  decidePiece(state, "material name?", 2500, host);
  decidePiece(state, "In step?", 4000, host);
  assert.ok(state.held.unfinished); // "in step": the number is to come
  decidePiece(state, "Noise pin coding.", 5500, host);
  decidePiece(state, "New step nine, spin coating.", 7000, host);
  assert.deepEqual(taken, []);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => [t.kind, t.step, t.column]), [["query", 9, "Material name 1"]]);
});

test("nothing follows words that only start a request: the did-not-catch line", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  assert.equal(holdDue(state), 1000 + HOLD_MS);
  decideHoldExpired(state, 1000 + HOLD_MS, host);
  assert.equal(taken.length, 1);
  assert.equal(taken[0].kind, "unfinished");
  assert.equal(taken[0].why, "held, nothing followed");
  // the line opened the follow-up window
  assert.equal(state.followUpUntil, 1000 + HOLD_MS + FOLLOW_UP_MS);
});

test("a question is not held forever: after the longest wait it is answered as it is", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is the", 1000, host);
  for (let t = 2500; t < 1000 + MAX_HOLD_MS; t += 1500) decidePiece(state, "the", t, host);
  assert.ok(holdDue(state) <= 1000 + MAX_HOLD_MS);
  assert.deepEqual(taken, []);
  decidePiece(state, "the", 1000 + MAX_HOLD_MS, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unfinished", "held, the longest wait"]]);
  assert.equal(state.held, null);
});

test("the rest comes too late, or with its own wake word: the held words stand alone", () => {
  let { taken, host } = recorder();
  let state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "what is the rotation speed", 1000 + HOLD_MS + 1, host);
  decideHoldExpired(state, holdDue(state), host);
  // held → did not catch (opens the window) → the late piece is a follow-up
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unfinished", "held, nothing followed"], ["query", "follow-up window"]]);

  ({ taken, host } = recorder());
  state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "Hi sand, next step.", 2000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["action", "wake word"]]); // the start is dropped quietly
});

test("a step number heard as a word is a whole command, done at once", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi Sand, go to step to.", 1000, host);
  assert.equal(state.held, null);
  assert.deepEqual(taken.map((t) => [t.kind, t.step]), [["action", 2]]);
});

test("dictation with a value, or another question, is not the rest of a question", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi Sand, what is empty?", 1000, host);
  decidePiece(state, "rotation speed 4000 for", 2500, host); // ends on a word no request ends on, but carries a value
  decidePiece(state, "all samples.", 4000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["query", "held, something else followed"]]);
  assert.equal(taken[0].words, "what is empty?");
  assert.equal(skipped.length, 2);
  // a question with a dangling end, then dictation without a value: the question as it was
  decidePiece(state, "Hi Sand, what is empty", 30000, host);
  decidePiece(state, "annealing temperature of the", 31000, host);
  assert.deepEqual(taken.slice(1).map((t) => [t.kind, t.words]), [["query", "what is empty"]]);
  // "next step" right after a question is a command of its own
  decidePiece(state, "Hi Sand, what is the rotation speed?", 60000, host);
  decidePiece(state, "next step", 61000, host);
  assert.deepEqual(taken.slice(2).map((t) => [t.kind, t.why]), [["query", "held, something else followed"], ["action", "follow-up window"]]);
});

test("a question whose column is on another step grows piece by piece", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi Sand, what is the material", 1000, host); // no material column on step 2: not understood yet
  decidePiece(state, "name", 2500, host);
  decidePiece(state, "in step 3.", 4000, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => [t.kind, t.step, t.column]), [["query", 3, "Material name 1"]]);
});

test("a question that went on into nothing is answered as it was; a fresh wake word drops a start quietly", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi Sand, what is empty", 1000, host);
  decidePiece(state, "in", 2500, host);
  assert.ok(state.held.unfinished);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => [t.kind, t.words]), [["query", "what is empty"]]);
  decidePiece(state, "Hi Sand, I want to know", 30000, host);
  decidePiece(state, "Hi Sand, go to step 3.", 31000, host);
  assert.deepEqual(taken.slice(1).map((t) => t.kind), ["action"]);
  assert.deepEqual(skipped.map((s) => s.why), ["held, a new request followed"]);
});

test("dictation or a command right after a question is not its rest", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is empty?", 1000, host);
  decidePiece(state, "rotation speed 4000 for all samples", 2000, host);
  // the question answered as it was; the dictation read on its own, in the follow-up window
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["query", "held, something else followed"]]);
  assert.deepEqual(skipped.map((s) => s.why), ["follow-up window: not a plain request"]);
  decidePiece(state, "Hi sand, what is the boiling point of ethanol?", 20000, host);
  decidePiece(state, "go to step 3", 21000, host);
  assert.deepEqual(taken.slice(1).map((t) => [t.kind, t.why]), [["unknown", "held, something else followed"], ["action", "follow-up window"]]);
});

test("a command is done at once; a question waits for its silence, dictation after it is not joined", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, next step.", 500, host);
  assert.equal(state.held, null);
  decidePiece(state, "Hi sand, what is empty?", 1000, host);
  assert.ok(state.held);
  assert.equal(holdDue(state), 1000 + SETTLE_MS);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["action", "wake word"], ["query", "held, nothing followed"]]);
  // dictation after the answer: not a request
  decidePiece(state, "rotation speed 4000 for all samples", 4000, host);
  assert.equal(taken.length, 2);
  // understood, but cut on a word no request ends on: the longer wait
  decidePiece(state, "Hi sand, what is empty in", 60000, host);
  assert.equal(holdDue(state), 60000 + HOLD_MS);
  decidePiece(state, "step 3", 61000, host);
  assert.equal(holdDue(state), 61000 + SETTLE_MS); // the silence counts from the last piece
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual([taken[2].kind, taken[2].step], ["query", 3]);
});

test("a command after held words is done at once, with them", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, go to", 1000, host);
  decidePiece(state, "step 3", 2000, host);
  assert.equal(state.held, null);
  assert.deepEqual(taken.map((t) => [t.kind, t.step, t.why]), [["action", 3, "joined with the piece after the pause"]]);
});

test("only the last request of a piece waits; the ones before it are done", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is the. Hi sand, what is the rotation speed in step 2?", 2000, host);
  assert.deepEqual(taken.map((t) => t.kind), ["unknown"]);
  assert.ok(state.held);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => t.kind), ["unknown", "query"]);
});

test("words sand does not understand wait too, then get the sorry line; dictation after it stays dictation", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, hmm.", 1000, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.equal(taken[0].kind, "unknown"); // the sorry line
  decidePiece(state, "rotation speed 3000 for all samples.", 4000, host);
  assert.equal(taken.length, 1);
  assert.equal(skipped.length, 1);
  decidePiece(state, "Hi sand, what is the boiling point of ethanol?", 5000, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.equal(taken[1].kind, "unknown");
});

test("the rest comes in two pieces: held on while it still only starts a request", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "the", 2000, host);
  assert.equal(state.held.words, "I want to know the");
  assert.equal(state.held.at, 1000); // the longest wait counts from the first piece
  assert.equal(state.held.last, 2000); // the silence from the last
  decidePiece(state, "rotation speed in step 2", 3000, host);
  decideHoldExpired(state, holdDue(state), host);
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
  decideHoldExpired(state, holdDue(state), host);
  decidePiece(state, "annealing temperature in step 2", 5000, host);
  decidePiece(state, "rotation speed 4000 for all samples", 6000, host);
  decidePiece(state, "go to step 3", 6000 + FOLLOW_UP_MS + 1, host); // the follow-up, answered at 6000, re-armed the window
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["query", "held, nothing followed"], ["query", "follow-up window"]]);
  assert.deepEqual(skipped.map((s) => s.why), ["follow-up window: not a plain request"]);
});

test("a question in the follow-up window waits for its silence too, and is joined", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, next", 1000, host);
  decidePiece(state, "what", 2000, host);
  assert.equal(taken.length, 1); // not the step summary at once
  assert.ok(state.held.window);
  decidePiece(state, "material name in step 3", 3000, host);
  assert.equal(taken.length, 1);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.slice(1).map((t) => [t.kind, t.step, t.column, t.why]), [["query", 3, "Material name 1", "follow-up window"]]);
  // a command is still done at once
  decidePiece(state, "go to step 3", 6000, host);
  assert.equal(taken[2].kind, "action");
  assert.equal(state.held, null);
  // words that may start a question and nothing after them: silence, no sorry line
  decidePiece(state, "what", 7000, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.equal(taken.length, 3);
  assert.equal(skipped.at(-1).why, "follow-up window: no request");
  // joined words must still be a plain request: dictation stays dictation
  decidePiece(state, "the", 12000, host);
  decidePiece(state, "film looks dry", 13000, host);
  assert.equal(taken.length, 3);
  assert.equal(state.held, null);
});

test("a dangling word after a whole question does not let dictation in", () => {
  const { taken, skipped, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is empty", 1000, host);
  decidePiece(state, "in", 2000, host);
  assert.ok(state.held.unfinished);
  decidePiece(state, "rotation speed 4000 for all samples", 3000, host);
  // the question as it was whole; the dictation read on its own
  assert.deepEqual(taken.map((t) => [t.kind, t.words, t.column]), [["query", "what is empty", undefined]]);
  assert.deepEqual(skipped.map((s) => s.why), ["follow-up window: not a plain request"]);
  // a step after the dangling word is still its rest
  decidePiece(state, "Hi sand, what is empty", 30000, host);
  decidePiece(state, "in", 31000, host);
  decidePiece(state, "step 3", 32000, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual([taken[1].kind, taken[1].step], ["query", 3]);
  // words that only started a request: a value after them is dictation as well
  decidePiece(state, "Hi sand, I want to know", 60000, host);
  decidePiece(state, "rotation speed 4000 for all samples", 61000, host);
  assert.deepEqual(taken.slice(2).map((t) => t.kind), ["unfinished"]);
});

test("while the user speaks, the silence has not begun; the longest wait still counts", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, what is empty", 1000, host);
  assert.equal(holdDue(state), 1000 + SETTLE_MS);
  decideSpeaking(state, 2500); // "in step three, evaporation" is being said
  assert.equal(holdDue(state), 2500 + SETTLE_MS);
  decideSpeaking(state, 4200);
  decidePiece(state, "in step three, evaporation", 5500, host);
  decideHoldExpired(state, holdDue(state), host);
  assert.deepEqual(taken.map((t) => [t.kind, t.step]), [["query", 3]]);
  // speaking on and on: answered with what there is
  decidePiece(state, "Hi sand, what is empty", 30000, host);
  decideSpeaking(state, 30000 + MAX_HOLD_MS - 100);
  assert.equal(holdDue(state), 30000 + MAX_HOLD_MS);
  decideSpeaking(newState(), 1000); // nothing held: nothing to do
});

test("the stop command is nobody's follow-up and joins nothing", () => {
  const { taken, host } = recorder();
  const state = newState();
  decidePiece(state, "Hi sand, I want to know", 1000, host);
  decidePiece(state, "Hey sand, stop recording.", 2000, host);
  assert.deepEqual(taken.map((t) => [t.kind, t.why]), [["unfinished", "held, something else followed"]]);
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
