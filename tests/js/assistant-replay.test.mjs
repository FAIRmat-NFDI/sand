import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { align, caseFromEvent, decide, failures, judge, report, score } from "../../evals/assistant/replay-logic.mjs";

const file = new URL("../../evals/assistant/cases.json", import.meta.url);
const DATA = JSON.parse(readFileSync(file, "utf8"));
const judged = DATA.cases.map((c) => judge(c, DATA.pages, DATA.shown));

test("the synthetic cases replay without an unknown miss", () => {
  assert.deepEqual(
    failures(judged).map((j) => [j.id, j.misses]),
    [],
  );
  const known = judged.filter((j) => j.misses.length);
  assert.ok(known.length >= 1 && known.every((j) => j.known));
});

test("the measures count what was noticed, right, and taken by mistake", () => {
  const s = score(judged);
  assert.equal(s.cases, DATA.cases.length);
  assert.ok(s.expected > s.noticed); // the known miss
  assert.equal(s.dictationTaken, 0);
  const text = report(judged);
  assert.match(text, /Request recall \| .* \| \d+ of \d+/);
  assert.match(text, /wake-misheard: request 1 not noticed.*\(known: #321/);
});

test("a wrong expectation is reported as a miss, with what was found", () => {
  const wrong = judge({ id: "x", heard: ["Hi Sand, go to step 3."], expect: { kind: "action", action: "step", step: 1 } }, DATA.pages, 2);
  assert.deepEqual(wrong.misses, ["request 1: step 3, expected 1"]);
  const dictation = judge({ id: "y", heard: ["Hi Sand, go to step 3."], expect: null }, DATA.pages, 2);
  assert.equal(dictation.misses.length, 1);
  assert.match(dictation.misses[0], /took dictation as a request/);
  const silent = judge({ id: "z", heard: ["annealing at 130 degrees"], expect: { kind: "action", action: "next" } }, DATA.pages, 2);
  assert.match(silent.misses[0], /not noticed/);
});

test("expected and taken requests are paired by content, not by position", () => {
  // a follow-up taken by mistake before the real request: the real one
  // is still found, the extra is dictation
  const kase = {
    id: "p",
    heard: [{ text: "Hi Sand, next step.", at: 0 }, { text: "go to step 1.", at: 3 }],
    expect: { kind: "action", action: "step", step: 1 },
  };
  const j = judge(kase, DATA.pages, 2);
  assert.equal(j.pairs[0].got.request.action, "step");
  assert.deepEqual(j.misses, ['took dictation as a request: "next step." (action)']);
  // a label with its unit is the same column
  const unit = judge({ id: "u", heard: ["Hi Sand, rotation speed in step 2."], expect: { kind: "query", query: "column", step: 2, column: "Rotation speed [rpm]" } }, DATA.pages, 2);
  assert.deepEqual(unit.misses, []);
  // a missed request does not take the match of the one after it
  const missed = judge({
    id: "m",
    heard: ["Hi Sand, go to step 2."],
    expect: [{ kind: "action", action: "step", step: 1 }, { kind: "action", action: "step", step: 2 }],
  }, DATA.pages, 3);
  assert.deepEqual(missed.misses, ['request 1 not noticed: {"kind":"action","action":"step","step":1}']);
  const s = score([missed]);
  assert.deepEqual([s.noticed, s.right, s.stepsRight], [1, 1, 1]);
  const { pairs, extra } = align([], []);
  assert.deepEqual([pairs, extra], [[], []]);
});

test("a taken step action moves the step the next request is about", () => {
  const taken = decide([{ text: "Hi Sand, go to step 3. Hi Sand, what is the material name?" }], DATA.pages, 2);
  assert.equal(taken.length, 2);
  assert.equal(taken[1].request.column, "Material name 1");
  // out of the window: dictation stays dictation
  const late = decide([{ text: "Hi Sand, next step.", at: 0 }, { text: "go to step 1.", at: 20 }], DATA.pages, 2);
  assert.equal(late.length, 1);
  // a piece without a time keeps the next one in the window
  const untimed = decide([{ text: "Hi Sand, next step." }, { text: "go to step 1.", at: 20 }], DATA.pages, 2);
  assert.equal(untimed.length, 2);
  // the sorry line arms the window too, as the browser's reply does
  const sorry = decide([{ text: "Hi Sand, what is the boiling point of ethanol?" }, { text: "go to step 1." }], DATA.pages, 2);
  assert.equal(sorry.length, 2);
  // next at the last step does not move
  const last = decide([{ text: "Hi Sand, next step. Hi Sand, which step is this?" }], DATA.pages, 3);
  assert.equal(last[1].request.step, 3);
});

test("a request cut by a pause is held as in the browser", () => {
  const cut = [{ text: "Hi Sand, I want to know", at: 0 }, { text: "the material name in step 3.", at: 2 }];
  const joined = decide(cut, DATA.pages, 2);
  assert.equal(joined.length, 1);
  assert.equal(joined[0].request.column, "Material name 1");
  assert.match(joined[0].why, /nothing followed/); // the question's silence
  // the rest comes too late: the timer has taken the held words alone,
  // and its sorry line opens the follow-up window for the late piece
  const late = decide([cut[0], { ...cut[1], at: 6 }], DATA.pages, 2);
  assert.deepEqual(late.map((t) => t.request.kind), ["unfinished", "query"]);
  assert.match(late[0].why, /nothing followed/);
  // held at the end: the timer still fires
  const alone = decide([{ text: "Hi Sand, what is the" }], DATA.pages, 2);
  assert.deepEqual(alone.map((t) => [t.request.kind, t.why]), [["unfinished", "held, nothing followed"]]);
});

test("an event file becomes a case to label", () => {
  const event = {
    step_label: "2: Spin Coating",
    heard: [{ at: 1.2, text: "Hi Sand, next step.", pending: false }],
    requests: [{ at: 1.2, words: "next step", sure: true, parsed: { kind: "action", action: "next" }, reply: "→ step 3", taken: true }],
  };
  const kase = caseFromEvent(event, "event-assistant-1");
  assert.equal(kase.shown, 2);
  assert.equal(caseFromEvent({ step_label: "Experiment Info" }, "e").shown, 0);
  assert.equal(kase.heard[0].text, "Hi Sand, next step.");
  assert.deepEqual(kase.did[0], { at: 1.2, words: "next step", taken: true, kind: "action", reply: "→ step 3", why: undefined });
  assert.match(kase.expect, /^FILL/);
});
