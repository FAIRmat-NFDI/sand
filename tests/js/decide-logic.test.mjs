import assert from "node:assert/strict";
import { test } from "node:test";

import { CALL_MS, FOLLOW_UP_MS, HOLD_MS, MAX_HOLD_MS, SETTLE_MS, decidePiece, decideReading, decideSpeaking, decideTime, dueAt, newState, pageAsked } from "../../src/sand/apis/static/assistant/decide-logic.js";

const go = (step) => ({ kind: "action", action: "step", step });
const column = (step, name) => ({ kind: "query", query: "column", step, column: name });
const forSand = (...requests) => ({ for_sand: true, complete: true, requests });
const CUT = { for_sand: true, complete: false, requests: [] };
const NOT_FOR_SAND = { for_sand: false, complete: true, requests: [] };

// A conversation: pieces come, the reader answers when the test says
// so, the timer fires when time passes. → what was read, taken, skipped
function talk() {
  const state = newState();
  // marked: of each reply, whether its words are marked in the note
  const log = { reads: [], taken: [], skipped: [], marked: [] };
  const host = {
    read: (words, sure, read, before) => log.reads.push({ words, sure, read, ...(before ? { before } : {}) }),
    take: (said, requests, why) => {
      log.taken.push({ words: said.words, requests, why, pieces: said.pieces.map((p) => p.at) });
      log.marked.push(said.marked);
    },
    skip: (open, why) => log.skipped.push({ words: open.words, why }),
  };
  return {
    state,
    log,
    piece: (text, now) => decidePiece(state, text, now, host),
    // the reader's answer to the last words asked
    answer: (reading, now) => decideReading(state, log.reads[log.reads.length - 1].read, reading, now, host),
    answerTo: (read, reading, now) => decideReading(state, read, reading, now, host),
    time: (now) => decideTime(state, now, host),
    speaking: (now) => decideSpeaking(state, now),
  };
}

test("a command is done when its reading comes", () => {
  const t = talk();
  t.piece("Hi Sand, go to step 3.", 1000);
  assert.deepEqual(t.log.reads, [{ words: "go to step 3.", sure: true, read: 1 }]);
  assert.equal(dueAt(t.state), 1000 + MAX_HOLD_MS); // the reader has not answered: the longest wait
  t.answer(forSand(go(3)), 1500);
  assert.deepEqual(t.log.taken, [{ words: "go to step 3.", requests: [go(3)], why: "read", pieces: [1000] }]);
  assert.equal(t.state.open, null);
});

test("dictation is never read", () => {
  const t = talk();
  t.piece("annealing at 130 degrees for 10 minutes", 1000);
  t.piece("the sand was dry", 2000);
  assert.deepEqual(t.log.reads, []);
});

test("a question waits for its silence: it may go on", () => {
  const t = talk();
  t.piece("Hi Sand, what is the material name", 1000);
  t.answer(forSand(column(2, "Material name")), 1400);
  assert.deepEqual(t.log.taken, []);
  assert.equal(dueAt(t.state), 1000 + SETTLE_MS);
  // it goes on: joined and read again, the first reading is dropped
  t.piece("in step 9?", 2000);
  assert.equal(t.log.reads[1].words, "what is the material name in step 9?");
  t.answerTo(1, forSand(column(2, "Material name")), 2100); // late, of the old words
  assert.deepEqual(t.log.taken, []);
  t.answer(forSand(column(9, "Material name")), 2400);
  t.time(2000 + SETTLE_MS);
  assert.deepEqual(t.log.taken, [{ words: "what is the material name in step 9?", requests: [column(9, "Material name")], why: "joined over a pause", pieces: [1000, 2000] }]);
});

test("the silence starts when the speaking stops", () => {
  const t = talk();
  t.piece("Hi Sand, what is the material name", 1000);
  t.answer(forSand(column(2, "Material name")), 1400);
  t.speaking(2400); // the open utterance grows: the user goes on
  t.time(1000 + SETTLE_MS);
  assert.deepEqual(t.log.taken, []);
  assert.equal(dueAt(t.state), 2400 + SETTLE_MS);
  // a reading that comes after the silence is acted on at once
  const late = talk();
  late.piece("Hi Sand, what is empty?", 1000);
  late.answer(forSand({ kind: "query", query: "empty" }), 1000 + SETTLE_MS + 500);
  assert.equal(late.log.taken.length, 1);
});

test("words cut by a pause wait for their rest", () => {
  const t = talk();
  t.piece("Hi Sand, can you go to", 1000);
  t.answer(CUT, 1400);
  assert.equal(dueAt(t.state), 1000 + HOLD_MS);
  t.piece("step four?", 3000);
  t.answer(forSand(go(4)), 3400);
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.requests]), [["can you go to step four?", [go(4)]]]);
  // the rest never comes: said to sand by name, it says so
  const alone = talk();
  alone.piece("Hi Sand, what is the", 1000);
  alone.answer(CUT, 1400);
  alone.time(1000 + HOLD_MS);
  assert.deepEqual(alone.log.taken.map((x) => [x.requests, x.why]), [[[{ kind: "unfinished" }], "the rest never came"]]);
  // not sure it was sand: nothing
  const unsure = talk();
  unsure.piece("Hey Sam, can you", 1000);
  unsure.answer(CUT, 1400);
  unsure.time(1000 + HOLD_MS);
  assert.deepEqual([unsure.log.taken, unsure.log.skipped], [[], [{ words: "Hey Sam, can you", why: "the rest never came" }]]);
});

test("the wake word, a pause, the request", () => {
  const t = talk();
  t.piece("spin coating done. Hi, Sand.", 1000);
  assert.deepEqual(t.log.reads, []);
  t.piece("Please go to step four.", 2500);
  assert.deepEqual(t.log.reads, [{ words: "Please go to step four.", sure: true, read: 1 }]);
});

test("a colleague's name: acted on only when the reader finds a request for sand", () => {
  const t = talk();
  t.piece("Hey Sam, pass me the pipette.", 1000);
  t.answer(NOT_FOR_SAND, 1400);
  assert.deepEqual([t.log.taken, t.log.skipped], [[], [{ words: "Hey Sam, pass me the pipette.", why: "not said to sand" }]]);
  assert.equal(t.state.followUpUntil, 0);
  t.piece("Hi, Sam. Please go to step four.", 5000);
  t.answer(forSand(go(4)), 5400);
  assert.deepEqual(t.log.taken.map((x) => x.requests), [[go(4)]]);
});

test("sand's own name and nothing it knows: the sorry line", () => {
  const t = talk();
  t.piece("Hi Sand, what is the boiling point of ethanol?", 1000);
  t.answer(forSand({ kind: "unknown" }), 1400);
  assert.deepEqual(t.log.taken.map((x) => [x.requests, x.why]), [[[{ kind: "unknown" }], "no request sand knows"]]);
  // the reader's reason goes with it
  const out = talk();
  out.piece("Hi Sand, start a timer.", 1000);
  out.answer(forSand({ kind: "unknown", why: "outside" }), 1400);
  assert.deepEqual(out.log.taken.map((x) => x.requests), [[{ kind: "unknown", why: "outside" }]]);
  // told to change the sheet: the note's, no reply
  const edit = talk();
  edit.piece("Hi Sand, set the rotation speed to 4000.", 1000);
  edit.answer(forSand({ kind: "unknown", why: "edit" }), 1400);
  assert.deepEqual(edit.log.taken, []);
  assert.deepEqual(edit.log.skipped.map((x) => x.why), ["a change: left to the note"]);
  // next to a request sand knows, only that one is done
  const both = talk();
  both.piece("Hi Sand, go to step 5 and set the speed to 4000.", 1000);
  both.answer(forSand(go(5), { kind: "unknown", why: "edit" }), 1400);
  assert.deepEqual(both.log.taken.map((x) => x.requests), [[go(5)]]);
  assert.deepEqual(both.log.marked, [false]); // the words are left to the edit
  const failed = talk();
  failed.piece("Hi Sand, next step.", 1000);
  failed.answer({ failed: true }, 1400);
  assert.deepEqual(failed.log.taken.map((x) => x.requests), [[{ kind: "failed" }]]);
});

test("a greeting that may be the call misheard is read, not named", () => {
  const t = talk();
  t.piece("Hi, son. Please go to the last step.", 1000);
  assert.deepEqual(t.log.reads, [{ words: "Hi, son. Please go to the last step.", sure: false, read: 1 }]);
  t.answer(forSand(go(9)), 1400);
  assert.equal(t.log.taken.length, 1);
  const talkToPeople = talk();
  talkToPeople.piece("Hi everyone, we start with step two.", 1000);
  talkToPeople.answer(NOT_FOR_SAND, 1400);
  assert.deepEqual(talkToPeople.log.taken, []);
});

test("after a reply, a retry needs no wake word; dictation stays dictation", () => {
  const t = talk();
  t.piece("Hi Sand, go to step 5.", 1000);
  t.answer(forSand(go(5)), 1400);
  t.piece("What's the substrate temperature", 4000);
  // the request answered before goes with it: "in step nine" alone says nothing
  assert.deepEqual(t.log.reads[1], { words: "What's the substrate temperature", sure: false, read: 2, before: "go to step 5." });
  t.answer(forSand(column(5, "Substrate temperature")), 4400);
  t.time(4000 + SETTLE_MS);
  assert.equal(t.log.taken.length, 2);
  // dictation in the window: read, not for sand, dropped at once
  t.piece("the rotation speed is 4000 for all samples.", 8000);
  t.answer(NOT_FOR_SAND, 8400);
  assert.equal(t.state.open, null);
  assert.deepEqual(t.log.skipped.map((x) => x.why), ["not said to sand"]);
  // the window has closed
  t.piece("go to step 1.", 4400 + FOLLOW_UP_MS + 6000);
  assert.equal(t.log.reads.length, 3);
});

test("called again before the first was settled", () => {
  // the first was whole: both are done, in order
  const t = talk();
  t.piece("Hi Sand, what is empty?", 1000);
  t.answer(forSand({ kind: "query", query: "empty" }), 1300);
  t.piece("Hi Sand, go to step 3.", 1800);
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.why]), [["what is empty?", "called again"]]);
  t.answer(forSand(go(3)), 2200);
  assert.equal(t.log.taken.length, 2);
  // the first was cut: the user started over
  const over = talk();
  over.piece("Hi Sand, what's the", 1000);
  over.answer(CUT, 1300);
  over.piece("Hi Sand, what's the solvent in step one?", 3000);
  assert.deepEqual([over.log.taken, over.log.skipped.map((x) => x.why)], [[], ["called again before its rest came"]]);
});

test("nothing is held longer than the longest wait", () => {
  const t = talk();
  t.piece("Hi Sand, what is the material", 1000);
  t.answer(forSand(column(2, "Material name")), 1300);
  for (let now = 2000; now < 1000 + MAX_HOLD_MS; now += 1000) {
    t.speaking(now);
    t.time(now);
  }
  assert.deepEqual(t.log.taken, []);
  assert.equal(dueAt(t.state), 1000 + MAX_HOLD_MS);
  t.time(1000 + MAX_HOLD_MS);
  assert.equal(t.log.taken.length, 1);
  // a piece after the longest wait is not its rest
  const late = talk();
  late.piece("Hi Sand, what is the", 1000);
  late.piece("annealing at 130 degrees", 1000 + MAX_HOLD_MS + 1);
  assert.deepEqual(late.log.taken.map((x) => [x.requests, x.why]), [[[{ kind: "failed" }], "not read in time"]]);
  assert.equal(late.log.reads.length, 2); // the late piece, in the window after the line
});

test("dictation right after a request is not joined into it", () => {
  // after a command, before its reading came: a piece of its own
  const t = talk();
  t.piece("Hi, Sand. Go to step five.", 1000);
  t.piece("The rotation speed is 4000.", 1450);
  assert.equal(t.log.reads.length, 1);
  t.answer(forSand(go(5)), 1600);
  assert.deepEqual(t.log.taken, [{ words: "Go to step five.", requests: [go(5)], why: "read", pieces: [1000] }]);
  // the dictation is read in the window after the reply, and left alone
  assert.equal(t.log.reads[1].words, "The rotation speed is 4000.");
  t.answer(NOT_FOR_SAND, 2000);
  assert.equal(t.log.taken.length, 1);
  // after a question: joined to ask, and taken out again when the
  // request is what it was without it
  const q = talk();
  q.piece("Hi Sand, what is empty?", 1000);
  q.answer(forSand({ kind: "query", query: "empty" }), 1300);
  q.piece("rotation speed 4000 for all samples.", 2000);
  q.answer(forSand({ kind: "query", query: "empty" }), 2300);
  q.time(1000 + SETTLE_MS);
  assert.deepEqual(q.log.taken.map((x) => [x.words, x.pieces]), [["what is empty?", [1000]]]);
  // heard while a question's reading is awaited: its rest
  const rest = talk();
  rest.piece("Hi Sand, what is the material name", 1000);
  rest.piece("in step nine?", 1300);
  rest.answerTo(1, forSand(column(2, "Material name")), 1500);
  assert.equal(rest.log.reads[1].words, "what is the material name in step nine?");
  rest.answer(forSand(column(9, "Material name")), 1900);
  rest.time(1300 + SETTLE_MS);
  assert.deepEqual(rest.log.taken.map((x) => [x.requests, x.pieces]), [[[column(9, "Material name")], [1000, 1300]]]);
});

test("the reader cuts the request out of a piece with dictation in it", () => {
  const t = talk();
  t.piece("Hi sand, go to step five. The rotation speed is 4000.", 1000);
  t.answer({ ...forSand(go(5)), said: "go to step five." }, 1400);
  assert.deepEqual(t.log.taken.map((x) => x.words), ["go to step five."]);
  // words that are not in the piece are not believed
  const odd = talk();
  odd.piece("Hi sand, go to step five.", 1000);
  odd.answer({ ...forSand(go(5)), said: "go to step 5" }, 1400);
  assert.deepEqual(odd.log.taken.map((x) => x.words), ["go to step five."]);
});

test("a question answered too early: its rest comes with the question", () => {
  const t = talk();
  t.piece("Hi Sand, what is the material name", 1000);
  t.answer(forSand(column(2, "Material name")), 1300);
  t.time(1000 + SETTLE_MS);
  assert.equal(t.log.taken.length, 1);
  t.piece("in step nine?", 5000);
  assert.deepEqual(t.log.reads[1], { words: "in step nine?", sure: false, read: 2, before: "what is the material name" });
  t.answer(forSand(column(9, "Material name")), 5300);
  t.time(5000 + SETTLE_MS);
  assert.deepEqual(t.log.taken.map((x) => x.requests[0].step), [2, 9]);
  // a call by name starts new: nothing before
  t.piece("Hi Sand, next step.", 8000);
  assert.equal(t.log.reads[2].before, undefined);
});

test("the wake word alone while a request is open starts over", () => {
  const t = talk();
  t.piece("Hi, Sand. What is the material name?", 1000);
  t.answer(forSand(column(2, "Material name")), 1300);
  t.piece("Hi, Sand.", 2000);
  // the question was whole: it is answered, not lost
  assert.deepEqual(t.log.taken.map((x) => x.words), ["What is the material name?"]);
  t.piece("Go to step five.", 2800);
  assert.deepEqual(t.log.reads[1], { words: "Go to step five.", sure: true, read: 2 });
  // in the window after a reply the wake word alone is not read
  const w = talk();
  w.piece("Hi Sand, next step.", 1000);
  w.answer(forSand({ kind: "action", action: "next" }), 1300);
  w.piece("Hi, Sand.", 3000);
  assert.equal(w.log.reads.length, 1);
});

test("the stop command is left to the recorder", () => {
  const t = talk();
  t.piece("Hey Sand, stop recording.", 1000);
  assert.deepEqual(t.log.reads, []);
});

test("the page a step action asks for", () => {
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

test("the wake word alone waits for its request only so long", () => {
  const t = talk();
  t.piece("Hi, Sand.", 1000);
  t.piece("Go to step five.", 1000 + CALL_MS - 1);
  assert.deepEqual(t.log.reads.map((r) => [r.words, r.sure]), [["Go to step five.", true]]);
  // a minute later the next sentence is the note's
  const late = talk();
  late.piece("Hi, Sand.", 1000);
  late.piece("The next step is annealing.", 1000 + CALL_MS);
  assert.deepEqual(late.log.reads, []);
});

test("dictation after sand's name is the note's", () => {
  const t = talk();
  t.piece("Hi Sand, the rotation speed is 4000 for all samples.", 1000);
  t.answer(NOT_FOR_SAND, 1400);
  assert.deepEqual(t.log.taken, []);
  assert.deepEqual(t.log.skipped.map((x) => x.why), ["not said to sand"]);
});

test("a rest whose reading fails is not answered as the question before it", () => {
  const t = talk();
  t.piece("Hi Sand, what is the temperature", 1000);
  t.answer(forSand(column(2, "Annealing temperature")), 1300);
  t.piece("in step nine?", 2000);
  t.answer({ failed: true }, 2400);
  // the failure line; only the words a reading took for the request are marked
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.requests, x.pieces]), [["what is the temperature", [{ kind: "failed" }], [1000]]]);
  assert.deepEqual(t.log.marked, [true]);
});

test("what no reading took for the request is never marked", () => {
  // dictation joined to a question, and its reading fails
  const t = talk();
  t.piece("Hi Sand, what is the temperature?", 1000);
  t.answer(forSand(column(2, "Annealing temperature")), 1300);
  t.piece("The rotation speed is 4000 for all samples.", 2000);
  t.answer({ failed: true }, 2400);
  assert.deepEqual(t.log.taken.map((x) => x.pieces), [[1000]]);
  // the wake word, then dictation, and the reader is down
  const down = talk();
  down.piece("Hi, Sand.", 1000);
  down.piece("The rotation speed is 4000 for all samples.", 2000);
  down.answer({ failed: true }, 2400);
  assert.deepEqual(down.log.taken.map((x) => x.requests), [[{ kind: "failed" }]]);
  assert.deepEqual(down.log.marked, [false]);
  // cut words the reader does not take for sand's
  const cut = talk();
  cut.piece("Hi, Sand.", 1000);
  cut.piece("The rotation speed is", 2000);
  cut.answer({ for_sand: false, complete: false, said: "", requests: [] }, 2400);
  cut.time(2000 + HOLD_MS);
  assert.deepEqual(cut.log.taken, []);
  // the reader's cut is not in the words: which part is the request's is not known
  const lost = talk();
  lost.piece("Hi Sand, go to step five. The speed is 4000.", 1000);
  lost.answer({ ...forSand(go(5)), said: null }, 1400);
  assert.deepEqual(lost.log.marked, [false]);
});

test("a question is answered when the talk after it goes on", () => {
  // one sentence of dictation a second, each read in 1.2 s
  const t = talk();
  t.piece("Hi Sand, what is the temperature?", 1000);
  t.answer(forSand(column(2, "Annealing temperature")), 1400);
  t.piece("The speed of sample 1 is 4000.", 2000);
  t.speaking(2900);
  t.piece("The speed of sample 2 is 4000.", 3000);
  t.answerTo(2, forSand(column(2, "Annealing temperature")), 3200);
  // the question is answered as soon as the talk is known not to be its rest
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.requests, x.pieces]), [["what is the temperature?", [column(2, "Annealing temperature")], [1000]]]);
  // the sentence heard meanwhile is read on its own, in the window after the reply
  assert.equal(t.log.reads[2].words, "The speed of sample 2 is 4000.");
});

test("the reader's cut is followed piece by piece", () => {
  const t = talk();
  t.piece("Hi Sand, what is the temperature", 1000);
  t.piece("in step 5", 1200);
  t.piece("5 milliliters of acetone", 1350);
  t.answerTo(1, { for_sand: true, complete: false, said: "what is the temperature", requests: [column(2, "Annealing temperature")] }, 1500);
  t.answer({ ...forSand(column(5, "Annealing temperature")), said: "what is the temperature in step 5" }, 1900);
  t.time(1350 + SETTLE_MS);
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.pieces]), [["what is the temperature in step 5", [1000, 1200]]]);
});

test("pieces heard while a question is read are taken out again when they were not its rest", () => {
  const t = talk();
  t.piece("Hi Sand, what is empty?", 1000);
  t.piece("Rotation speed 4000", 1200);
  t.piece("for all samples.", 1350);
  t.answerTo(1, forSand({ kind: "query", query: "empty" }), 1500);
  assert.equal(t.log.reads[1].words, "what is empty? Rotation speed 4000 for all samples.");
  t.answer(forSand({ kind: "query", query: "empty" }), 1900);
  t.time(1350 + SETTLE_MS); // the silence counts from the last words heard
  assert.deepEqual(t.log.taken.map((x) => [x.words, x.pieces]), [["what is empty?", [1000]]]);
});

test("the request sent along with a follow-up does not grow without end", () => {
  const t = talk();
  let now = 1000;
  t.piece("Hi Sand, next step.", now);
  t.answer(forSand({ kind: "action", action: "next" }), (now += 300));
  for (let i = 0; i < 40; i++) {
    t.piece("and then the next step after that one please", (now += 2000));
    t.answer(forSand({ kind: "action", action: "next" }), (now += 300));
  }
  assert.ok(t.log.reads.every((r) => (r.before ?? "").length <= 400));
});
