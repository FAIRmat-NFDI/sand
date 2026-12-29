import assert from "node:assert/strict";
import test from "node:test";

import { chatItems, markRequest, pieceParts, wordsAfterPieces } from "../../src/sand/apis/static/lab-chat-logic.js";

const piece = (text) => ({ kind: "piece", text, marks: [] });
// the shown step's notes as labNotes gives them: newest first
const NOTES = [
  { id: "c", datetime: "2026-12-25T11:35:00Z", text: "", pending: true },
  { id: "b", datetime: "2026-12-25T11:33:00Z", text: "then annealing", pending: false },
  { id: "a", datetime: "2026-12-25T11:31:00Z", text: "spin coating at 3000", pending: false },
];

test("the step's stored notes come oldest first, a note without text as transcribing", () => {
  const items = chatItems(NOTES, [], "d1", "2: Spin Coating", "");
  assert.deepEqual(items.map((i) => [i.kind, i.text]), [["note", "spin coating at 3000"], ["note", "then annealing"], ["pending", ""]]);
  assert.equal(items[0].time, "2026-12-25T11:31:00Z");
});

test("a running recording's pieces and replies follow, the words being spoken last", () => {
  const running = { conn: 1, draft: "d1", label: "3: Evaporation", running: true, startedAt: "2026-12-25T11:40:00Z", entryId: null, entries: [piece("Hi Sand, go to step 5."), { kind: "reply", text: "→ step 5", words: "go to step 5." }, piece("the film is dry")] };
  const items = chatItems(NOTES, [running], "d1", "2: Spin Coating", "and the thick");
  assert.deepEqual(items.slice(3).map((i) => [i.kind, i.text]), [["piece", "Hi Sand, go to step 5."], ["reply", "→ step 5"], ["piece", "the film is dry"], ["typing", "and the thick"]]);
  assert.equal(items[3].time, "2026-12-25T11:40:00Z"); // the first bubble carries the time
  assert.equal(items[4].time, "");
});

test("while sand waits for its reader the chat shows its dots, after the words", () => {
  const entries = [piece("Hi Sand, go to step 5.")];
  const waiting = { conn: 1, draft: "d1", label: "2: Spin Coating", running: true, startedAt: "2026-12-25T11:40:00Z", entryId: null, thinking: 1, entries };
  assert.deepEqual(chatItems([], [waiting], "d1", "2: Spin Coating", "and").map((i) => i.kind), ["piece", "thinking", "typing"]);
  // one bubble for any number of readings on their way; none once answered or stopped
  assert.equal(chatItems([], [{ ...waiting, thinking: 2 }], "d1", "2: Spin Coating", "").filter((i) => i.kind === "thinking").length, 1);
  assert.equal(chatItems([], [{ ...waiting, thinking: 0 }], "d1", "2: Spin Coating", "").some((i) => i.kind === "thinking"), false);
  assert.equal(chatItems([], [{ ...waiting, running: false, whole: true }], "d1", "2: Spin Coating", "").some((i) => i.kind === "thinking"), false);
});

test("a stopped recording stays with its step, piece by piece, where its note is", () => {
  const done = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: null, entries: [piece("one"), piece("two")] };
  // not yet stored: after the notes, on its own step only
  assert.deepEqual(chatItems(NOTES, [done], "d1", "2: Spin Coating", "").slice(3).map((i) => i.text), ["one", "two"]);
  assert.equal(chatItems([], [done], "d1", "3: Evaporation", "").length, 0); // another step: its own notes, not this recording
  // stored as note b: its pieces stand where b is, the one text is not shown
  const stored = { ...done, entryId: "b" };
  assert.deepEqual(chatItems(NOTES, [stored], "d1", "2: Spin Coating", "").map((i) => i.text), ["spin coating at 3000", "one", "two", ""]);
});

test("a recording is its own draft's: the same step label in another draft shows nothing of it", () => {
  const reply = { kind: "reply", text: "→ step 5", words: "go to step 5." };
  const done = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: null, entries: [piece("Hi Sand, go to step 5."), reply] };
  assert.equal(chatItems([], [done], "d1", "2: Spin Coating", "").length, 2);
  assert.deepEqual(chatItems([], [done], "d2", "2: Spin Coating", ""), []);
  assert.deepEqual(chatItems([], [{ ...done, running: true }], "d2", "2: Spin Coating", ""), []);
});

test("pieces that are not the whole recording: the stored note is shown, with sand's replies", () => {
  const reply = { kind: "reply", text: "→ step 5", words: "go to step 5." };
  const base = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, startedAt: "2026-12-25T11:34:00Z", entryId: "b" };
  const texts = (recording) => chatItems(NOTES, [recording], "d1", "2: Spin Coating", "").map((i) => [i.kind, i.text]);
  // no live transcript at all: the note as stored
  assert.deepEqual(texts({ ...base, whole: false, entries: [] })[1], ["note", "then annealing"]);
  // the relay broke off after one piece: the note, not half of it
  assert.deepEqual(texts({ ...base, whole: false, entries: [piece("Hi Sand, go to step 5."), reply] }).slice(1, 3), [["note", "then annealing"], ["reply", "→ step 5"]]);
  // while the note has no text yet: transcribing
  assert.deepEqual(texts({ ...base, entryId: "c", whole: false, entries: [] })[2], ["pending", ""]);
});

test("the words made final after the stop are what the pieces lack", () => {
  const entries = [piece("spin coating at 3000."), { kind: "reply", text: "…", words: "" }, piece("Then annealing")];
  assert.equal(wordsAfterPieces(entries, "spin coating at 3000. Then annealing  at 100 degrees."), "at 100 degrees.");
  assert.equal(wordsAfterPieces(entries, "spin coating at 3000. Then annealing"), "");
  assert.equal(wordsAfterPieces([], "all of it came late"), "all of it came late");
  // no transcript, or one the pieces are not the start of: no guess
  assert.equal(wordsAfterPieces(entries, ""), null);
  assert.equal(wordsAfterPieces([], ""), null);
  assert.equal(wordsAfterPieces(entries, "something else"), null);
});

test("the words sand took are marked from the wake word to their end", () => {
  const entries = [piece("spin coating at 3000. Hi, Sand. Go to step 5.")];
  markRequest(entries, "Go to step 5.");
  assert.deepEqual(pieceParts(entries[0]), [{ text: "spin coating at 3000. ", said: false }, { text: "Hi, Sand. Go to step 5.", said: true }]);
  // two requests in one piece, marked in the order they were said
  const two = [piece("Hi Sand, go to step 3. Hi Sand, what is the material name?")];
  markRequest(two, "go to step 3.");
  markRequest(two, "what is the material name?");
  assert.deepEqual(pieceParts(two[0]).map((p) => [p.said, p.text]), [[true, "Hi Sand, go to step 3."], [false, " "], [true, "Hi Sand, what is the material name?"]]);
});

test("a request held over a pause spans two pieces; a follow-up is a whole piece", () => {
  const entries = [piece("the film is dry. Hi sand, I want to know"), piece("the material name in step 3.")];
  markRequest(entries, "I want to know the material name in step 3.");
  assert.deepEqual(pieceParts(entries[0]), [{ text: "the film is dry. ", said: false }, { text: "Hi sand, I want to know", said: true }]);
  assert.deepEqual(pieceParts(entries[1]), [{ text: "the material name in step 3.", said: true }]);
  const follow = [piece("Hi sand, what is the annealing temperature?"), { kind: "reply", text: "…", words: "" }, piece("annealing temperature in step 2")];
  markRequest(follow, "annealing temperature in step 2");
  assert.deepEqual(pieceParts(follow[2]), [{ text: "annealing temperature in step 2", said: true }]);
  assert.deepEqual(follow[0].marks, []);
});

test("held words whose rest never came are marked in their own piece", () => {
  const entries = [piece("the film is dry. Hi sand, I want to know"), piece("pass me the pipette")];
  markRequest(entries, "I want to know");
  assert.deepEqual(pieceParts(entries[0]).map((p) => [p.said, p.text]), [[false, "the film is dry. "], [true, "Hi sand, I want to know"]]);
  assert.deepEqual(entries[1].marks, []);
  // the same words said twice: the later one is marked
  const twice = [piece("Hi sand go to step 2. Hi sand go to step 2.")];
  markRequest(twice, "go to step 2.");
  assert.deepEqual(twice[0].marks, [{ from: 22, to: 43 }]);
  markRequest(twice, "go to step 2.");
  assert.deepEqual(twice[0].marks, [{ from: 0, to: 21 }, { from: 22, to: 43 }]);
});

test("words that are not in the pieces mark nothing", () => {
  const entries = [piece("the film is dry")];
  markRequest(entries, "go to step 5");
  assert.deepEqual(entries[0].marks, []);
  assert.deepEqual(pieceParts(entries[0]), [{ text: "the film is dry", said: false }]);
});
