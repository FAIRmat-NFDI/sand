import assert from "node:assert/strict";
import test from "node:test";

import { chatItems, markRequest, pieceParts, stepDividers, wordsAfterPieces } from "../../src/sand/apis/static/lab-chat-logic.js";

const piece = (text) => ({ kind: "piece", text, marks: [] });
// the draft's notes as labNotes gives them: newest first
const NOTES = [
  { id: "c", datetime: "2026-12-25T11:35:00Z", text: "", pending: true },
  { id: "b", datetime: "2026-12-25T11:33:00Z", text: "then annealing", pending: false },
  { id: "a", datetime: "2026-12-25T11:31:00Z", text: "spin coating at 3000", pending: false },
];

test("the stored notes come oldest first, a note without text as transcribing", () => {
  const items = chatItems(NOTES, [], "d1", "");
  assert.deepEqual(items.map((i) => [i.kind, i.text]), [["note", "spin coating at 3000"], ["note", "then annealing"], ["pending", ""]]);
  assert.equal(items[0].time, "2026-12-25T11:31:00Z");
});

test("a running recording's pieces and replies follow, the words being spoken last", () => {
  const running = { conn: 1, draft: "d1", label: "3: Evaporation", running: true, startedAt: "2026-12-25T11:40:00Z", entryId: null, entries: [piece("Hi Sand, go to step 5."), { kind: "reply", text: "→ step 5", words: "go to step 5." }, piece("the film is dry")] };
  const items = chatItems(NOTES, [running], "d1", "and the thick");
  assert.deepEqual(items.slice(3).map((i) => [i.kind, i.text]), [["piece", "Hi Sand, go to step 5."], ["reply", "→ step 5"], ["piece", "the film is dry"], ["typing", "and the thick"]]);
  assert.equal(items[3].time, "2026-12-25T11:40:00Z"); // the first bubble carries the time
  assert.equal(items[4].time, "");
});

test("while sand waits for its reader the chat shows its dots, after the words", () => {
  const entries = [piece("Hi Sand, go to step 5.")];
  const waiting = { conn: 1, draft: "d1", label: "2: Spin Coating", running: true, startedAt: "2026-12-25T11:40:00Z", entryId: null, thinking: 1, entries };
  assert.deepEqual(chatItems([], [waiting], "d1", "and").map((i) => i.kind), ["piece", "thinking", "typing"]);
  // one bubble for any number of readings on their way; none once answered or stopped
  assert.equal(chatItems([], [{ ...waiting, thinking: 2 }], "d1", "").filter((i) => i.kind === "thinking").length, 1);
  assert.equal(chatItems([], [{ ...waiting, thinking: 0 }], "d1", "").some((i) => i.kind === "thinking"), false);
  assert.equal(chatItems([], [{ ...waiting, running: false, whole: true }], "d1", "").some((i) => i.kind === "thinking"), false);
});

test("a stopped recording stays piece by piece, where its note is", () => {
  const done = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: null, entries: [piece("one"), piece("two")] };
  // not yet stored: after the notes
  assert.deepEqual(chatItems(NOTES, [done], "d1", "").slice(3).map((i) => i.text), ["one", "two"]);
  // stored as note b: its pieces stand where b is, the one text is not
  // shown; no run has read it yet, so sand's dots follow it
  const stored = { ...done, entryId: "b" };
  assert.deepEqual(chatItems(NOTES, [stored], "d1", "").map((i) => [i.kind, i.text]), [["note", "spin coating at 3000"], ["piece", "one"], ["piece", "two"], ["thinking", ""], ["pending", ""]]);
});

const REPORT = {
  entry_id: "b",
  text: "then annealing",
  preview: "6: Annealing · Annealing time [min]: 10 → 20, all 12 samples\n   from \"then annealing\"\nunsure: \"and the temperature\"\n   which column\n",
  ready: [{ key: "k1", line: "6: Annealing · Annealing time [min]: 10 → 20, all 12 samples", checks: ["you said twenty; it holds 10"] }],
};

test("what the job made of a note follows it: each edit with its checks, then what was not placed", () => {
  const job = { reports: { b: REPORT }, running: false, error: "" };
  const items = chatItems(NOTES, [], "d1", "", job);
  assert.deepEqual(items.map((i) => i.kind), ["note", "note", "proposals", "pending"]);
  assert.deepEqual(items[2].lines, [
    { kind: "edit", text: "6: Annealing · Annealing time [min]: 10 → 20, all 12 samples" },
    { kind: "check", text: "check: you said twenty; it holds 10" },
    { kind: "problem", text: "unsure: \"and the temperature\"" },
    { kind: "problem", text: "which column" },
  ]);
  assert.equal(items[2].edited, false);
  // its confirmed edits the sheet refused to write: said last, as the full view says it
  const refused = { reports: { b: { ...REPORT, refused: "the sheet changed since the edit was read" } }, running: false, error: "" };
  assert.deepEqual(chatItems(NOTES, [], "d1", "", refused)[2].lines.at(-1), { kind: "problem", text: "Not written: the sheet changed since the edit was read" });
  // a note without a report: nothing when no run goes, the dots while one runs
  assert.equal(chatItems(NOTES, [], "d1", "", { reports: {}, running: false, error: "" }).some((i) => i.kind === "thinking"), false);
  assert.deepEqual(chatItems(NOTES, [], "d1", "", { reports: {}, running: true, error: "" }).map((i) => i.kind), ["note", "thinking", "note", "thinking", "pending"]);
});

test("a report of other words is not this note's; a failed run is said once under the note it did not read", () => {
  const stale = { reports: { b: { ...REPORT, text: "then annealing at 100" } }, running: false, error: "" };
  assert.equal(chatItems(NOTES, [], "d1", "", stale).some((i) => i.kind === "proposals"), false);
  const failed = { reports: { a: { ...REPORT, entry_id: "a", text: "spin coating at 3000", ready: [], preview: "" } }, running: false, error: "the model gave no answer" };
  const items = chatItems(NOTES, [], "d1", "", failed);
  assert.deepEqual(items.map((i) => [i.kind, i.text ?? i.lines.length]), [["note", "spin coating at 3000"], ["proposals", 0], ["note", "then annealing"], ["failed", "Not read: the model gave no answer"], ["pending", ""]]);
});

test("the chat keeps the words as heard: a note corrected in the full view says so under its proposals", () => {
  // the stored text is the heard words with sand's requests marked «…»: not a correction
  const heard = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: "b", entries: [piece("Hi sand, go to step 6. then annealing")] };
  const marked = NOTES.map((n) => (n.id === "b" ? { ...n, text: "«Hi sand, go to step 6.» then annealing" } : n));
  const same = chatItems(marked, [heard], "d1", "", { reports: { b: { ...REPORT, text: "«Hi sand, go to step 6.» then annealing" } }, running: false, error: "" });
  assert.equal(same.find((i) => i.kind === "proposals").edited, false);
  // corrected by hand ("then annealing at 100", the server says so) and read again
  const notes = NOTES.map((n) => (n.id === "b" ? { ...n, text: "then annealing at 100", corrected: true } : n));
  const report = { ...REPORT, text: "then annealing at 100" };
  const edited = chatItems(notes, [heard], "d1", "", { reports: { b: report }, running: false, error: "" });
  assert.deepEqual(edited.map((i) => i.kind), ["note", "piece", "proposals", "pending"]);
  assert.equal(edited[2].edited, true);
});

test("when a run cannot go (a recording without text) the notes say why instead of waiting", () => {
  const saved = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: "b", entries: [piece("then annealing")] };
  const stuck = { reports: {}, running: false, error: "a recording has no text" };
  const items = chatItems(NOTES, [saved], "d1", "", stuck);
  assert.deepEqual(items.map((i) => [i.kind, i.text]), [["note", "spin coating at 3000"], ["failed", "Not read: a recording has no text"], ["piece", "then annealing"], ["failed", "Not read: a recording has no text"], ["pending", ""]]);
  const unlisted = { ...saved, entryId: "new" };
  assert.equal(chatItems(NOTES, [unlisted], "d1", "", stuck).some((i) => i.kind === "thinking"), false);
});

test("a recording saved but not yet in the notes list gets the dots: a run will read it", () => {
  const saved = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:50:00Z", entryId: "new", entries: [piece("speed 3000")] };
  assert.deepEqual(chatItems(NOTES, [saved], "d1", "").slice(3).map((i) => i.kind), ["piece", "thinking"]);
  const unsaved = { ...saved, entryId: null };
  assert.deepEqual(chatItems(NOTES, [unsaved], "d1", "").slice(3).map((i) => i.kind), ["piece"]);
});

test("a recording is its own draft's: the same step label in another draft shows nothing of it", () => {
  const reply = { kind: "reply", text: "→ step 5", words: "go to step 5." };
  const done = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, whole: true, startedAt: "2026-12-25T11:34:00Z", entryId: null, entries: [piece("Hi Sand, go to step 5."), reply] };
  assert.equal(chatItems([], [done], "d1", "").length, 2);
  assert.deepEqual(chatItems([], [done], "d2", ""), []);
  assert.deepEqual(chatItems([], [{ ...done, running: true }], "d2", ""), []);
});

test("pieces that are not the whole recording: the stored note is shown, with sand's replies", () => {
  const reply = { kind: "reply", text: "→ step 5", words: "go to step 5." };
  const base = { conn: 1, draft: "d1", label: "2: Spin Coating", running: false, startedAt: "2026-12-25T11:34:00Z", entryId: "b" };
  const texts = (recording) => chatItems(NOTES, [recording], "d1", "").map((i) => [i.kind, i.text]);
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

test("one chat for the whole draft: a line wherever the step changes", () => {
  const notes = [
    { id: "d", label: "6: Annealing", datetime: "2026-12-25T11:40:00Z", text: "ten minutes", pending: false },
    { id: "c", label: "", datetime: "2026-12-25T11:36:00Z", text: "typed in the full view", pending: false },
    { id: "b", label: "3: Spin Coating", datetime: "2026-12-25T11:33:00Z", text: "step 6, the temperature is 120", pending: false },
    { id: "a", label: "3: Spin Coating", datetime: "2026-12-25T11:31:00Z", text: "speed 3000", pending: false },
  ];
  const running = { conn: 1, draft: "d1", label: "Experiment Info", running: true, startedAt: "2026-12-25T11:45:00Z", entryId: null, entries: [piece("the date")] };
  const items = stepDividers(chatItems(notes, [running], "d1", "is"));
  assert.deepEqual(items.map((i) => [i.kind, i.text]), [
    ["divider", "at step 3 \u00b7 Spin Coating"],
    ["note", "speed 3000"],
    ["note", "step 6, the temperature is 120"], // the step it was said at, not the one it names
    ["divider", "in the full view"],
    ["note", "typed in the full view"],
    ["divider", "at step 6 \u00b7 Annealing"],
    ["note", "ten minutes"],
    ["divider", "at Experiment Info"],
    ["piece", "the date"],
    ["typing", "is"], // of the running recording: no line before it
  ]);
  assert.deepEqual(stepDividers([]), []);
});

test("sand's lines after a note belong to the note's step: no line between", () => {
  const notes = [{ id: "a", label: "3: Spin Coating", datetime: "2026-12-25T11:31:00Z", text: "speed 3000", pending: false }];
  const job = { reports: {}, running: true, error: "" };
  assert.deepEqual(stepDividers(chatItems(notes, [], "d1", "", job)).map((i) => i.kind), ["divider", "note", "thinking"]);
});
