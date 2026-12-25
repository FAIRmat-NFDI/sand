import assert from "node:assert/strict";
import { test } from "node:test";

import { OUT_OF_SCOPE, answer, feedbackLine, grounded, looksUnfinished, matchColumn, normalise, parseRequest, valueFree } from "../../src/sand/apis/static/assistant/assistant-logic.js";

const PAGES = [
  { position: 0, label: "Experiment Info", title: "Experiment Info", sub: ["42 samples"], rows: [{ name: "Batch", value: "275nmPbI2" }], unfilled: ["Notes"] },
  {
    position: 1,
    label: "1: Cleaning UV-Ozone",
    title: "1. Cleaning UV-Ozone",
    sub: [],
    rows: [{ name: "Time [minute]", value: "15" }],
    unfilled: [],
  },
  {
    position: 2,
    label: "2: Spin Coating",
    title: "2. Spin Coating",
    sub: ["Ethanolwashing", "washing"],
    rows: [
      { name: "Solvent 1 name", value: "Ethanol" },
      { name: "Solvent 1 volume [uL]", value: "80 uL" },
      { name: "Rotation speed [rpm]", value: "3000 rpm" },
      { name: "Annealing temperature [°C]", value: "100 °C" },
      { name: "Spin time [s]", value: "30 s · some empty", partly: true },
    ],
    unfilled: ["Spin Delay [s]", "Notes"],
  },
];

const parse = (text, index = 2) => parseRequest(text, PAGES, index);

test("the wake word and filler are dropped", () => {
  assert.equal(normalise("Hey Sand, please go to step three!"), "go to step three");
  assert.equal(normalise("sand next step"), "next step");
});

test("page actions, with the sentence dot speech-to-text writes", () => {
  assert.equal(parse("Next step.").action, "next");
  assert.equal(parse("Stop.").action, "stop_note");
  assert.equal(parse("No.").kind, "no");
  assert.equal(parse("Yes.").kind, "yes");
  assert.equal(parse("start notes").action, "start_note");
  assert.equal(parse("one step back").action, "previous");
  assert.equal(parse("step back").action, "previous");
  assert.equal(parse("next step").action, "next");
  assert.equal(parse("hey sand, next").action, "next");
  assert.equal(parse("previous step").action, "previous");
  assert.equal(parse("go back").action, "previous");
  assert.equal(parse("start a new note").action, "start_note");
  assert.equal(parse("stop recording").action, "stop_note");
  assert.equal(parse("stop").action, "stop_note");
  assert.equal(parse("discard the note").action, "discard_note");
});

test("step N, however the number was said", () => {
  for (const text of ["step 3", "Go to step 3.", "step three", "open step number 3", "step 3rd", "step third", "the third step", "take me to the third step", "back to step 3", "now step 3", "step to"]) {
    const r = parse(text);
    assert.deepEqual([r.kind, r.action, r.step], ["action", "step", text === "step to" ? 2 : 3], text);
  }
  assert.deepEqual([parse("go to the last step").step, parse("the first step").step], [2, 1]);
  for (const text of ["go to experiment info", "experimental info", "the exp info", "step 0", "step zero"]) {
    assert.deepEqual([parse(text).action, parse(text).step], ["step", 0], text);
  }
  assert.equal(parse("what is empty in the experiment info").query, "empty");
  assert.equal(parse("what is empty in the experiment info").step, 0);
  assert.equal(parse("last").kind, "unknown"); // not "previous": the last step is a step
});

test("yes and no are their own kind", () => {
  assert.equal(parse("yes").kind, "yes");
  assert.equal(parse("no").kind, "no");
});

test("queries name their step, or take the shown one", () => {
  assert.deepEqual(parse("what is step 2 about"), { kind: "query", query: "step", step: 2, words: "what is step 2 about" });
  assert.equal(parse("What's step 2 about?").query, "step");
  assert.equal(parse("What's missing?").query, "empty");
  assert.equal(parse("step 2 empty").query, "empty");
  assert.equal(parse("step 9 rotation speed").query, "step"); // answered as "no step 9"
  assert.equal(parse("what is empty in step 2").query, "empty");
  assert.equal(parse("what is still missing", 1).step, 1);
  assert.equal(parse("which columns are not filled").query, "empty");
  assert.equal(parse("how many samples").query, "samples");
  assert.equal(parse("how many samples").step, 0);
  assert.equal(parse("which step is this").query, "where");
});

test("a column query matches the sheet's header, unit and case aside", () => {
  assert.deepEqual(parse("step 2 rotation speed"), { kind: "query", query: "column", step: 2, column: "Rotation speed [rpm]", words: "step 2 rotation speed" });
  assert.equal(parse("what is the solvent volume in step 2").column, "Solvent 1 volume [uL]");
  assert.equal(parse("annealing temperature of step two").column, "Annealing temperature [°C]");
  assert.equal(parse("spin delay").column, "Spin Delay [s]"); // the shown step, an unfilled column
});

test("matchColumn is strict enough", () => {
  const headers = ["Solvent 1 name", "Solvent 2 name", "Rotation speed [rpm]"];
  assert.equal(matchColumn("rotation speed", headers), "Rotation speed [rpm]");
  assert.equal(matchColumn("rotation spede", headers), "Rotation speed [rpm]");
  assert.equal(matchColumn("solvent name", headers), null); // two equally close
  // a numbered header, no number said: matched with misheard words around it; a header that is only a number matches nothing by that
  assert.equal(matchColumn("material name in step noise new", ["Material name 1"]), "Material name 1");
  assert.equal(matchColumn("material", ["1"]), null);
  assert.equal(matchColumn("solvent 2 name", ["Solvent 1 name"]), null); // another number
  assert.equal(matchColumn("sample area", ["Sample", "Sample area [cm^2]"]), "Sample area [cm^2]"); // exact beats contained
  assert.equal(matchColumn("material", ["Material name", "Material name 1"]), "Material name");
  assert.equal(matchColumn("sub batch", ["Batch", "Subbatch"]), "Subbatch");
  assert.equal(matchColumn("no", ["Notes"]), null);
  assert.equal(matchColumn("boiling point", headers), null);
  assert.equal(matchColumn("", headers), null);
});

test("what the grammar does not know is unknown", () => {
  assert.equal(parse("what is the boiling point of ethanol").kind, "unknown");
  assert.equal(parse("").kind, "unknown");
  assert.equal(parse("what did we use last time").kind, "unknown");
});

test("answers come from the pages and name their facts", () => {
  assert.deepEqual(answer(parse("step 2 rotation speed"), PAGES), {
    text: "Step 2, Spin Coating, rotation speed: 3000 rpm.",
    facts: [{ step: 2, name: "Rotation speed [rpm]", value: "3000 rpm" }],
  });
  assert.equal(answer(parse("spin delay"), PAGES).text, "Step 2, Spin Coating, spin delay: not filled yet.");
  assert.equal(
    answer(parse("what is empty in step 2"), PAGES).text,
    "Step 2, Spin Coating: 2 not filled: spin delay, notes; 1 for some samples only: spin time.",
  );
  assert.equal(answer(parse("step 2 spin time"), PAGES).text, "Step 2, Spin Coating, spin time: 30 s, empty for some samples.");
  assert.equal(answer(parse("what is empty in step 1"), PAGES).text, "Step 1, Cleaning UV-Ozone: everything is filled.");
  assert.equal(answer(parse("what is step 2 about"), PAGES).text, "Step 2, Spin Coating, Ethanolwashing, washing. 5 values filled (1 for some samples only), 2 not filled.");
  assert.equal(answer(parse("how many samples"), PAGES).text, "42 samples.");
  assert.equal(answer(parse("which step is this"), PAGES).text, "Step 2, Spin Coating.");
  assert.equal(answer(parse("what is step 9 about"), PAGES).text, "There is no step 9. The last step is 2.");
});

test("every answer is grounded; a made-up value is not", () => {
  for (const text of ["step 2 rotation speed", "spin delay", "what is empty in step 2", "step 2 spin time", "how many samples", "what is step 1 about"]) {
    const a = answer(parse(text), PAGES);
    assert.ok(grounded(a.facts, PAGES), text);
  }
  assert.equal(grounded([{ step: 2, name: "Rotation speed [rpm]", value: "4000 rpm" }], PAGES), false);
  assert.equal(grounded([{ step: 7, name: "title", value: "x" }], PAGES), false);
  assert.equal(grounded([{ step: 2, name: "samples", value: "Ethanolwashing" }], PAGES), false);
});

test("the out-of-scope line and the feedback lines", () => {
  assert.equal(answer({ query: "weather", step: 2 }, PAGES).text, OUT_OF_SCOPE);
  assert.equal(feedbackLine(parse("step 3")), "→ step 3");
  assert.equal(feedbackLine(parse("next")), "→ next step");
  assert.equal(feedbackLine(parse("stop")), "■ note saved");
});

test("a follow-up without the wake word: a request only when it carries no value", () => {
  const free = (text) => valueFree(parse(text), PAGES);
  assert.equal(free("annealing temperature in step 2?"), true);
  assert.equal(free("what is the annealing temperature"), true);
  assert.equal(free("what is a rotation speed in step 2"), true); // "a" is no unit
  assert.equal(free("annealing temperature"), false); // dictation split by a pause: "… | 130 for all samples"
  assert.equal(free("rotation speed in step 2"), true);
  assert.equal(free("what is the solvent 1 name in step 2"), true);
  assert.equal(free("solvent 1 name is ethanol"), false); // a text value
  assert.equal(free("annealing temperature in step 2 room temperature"), false);
  assert.equal(free("what is the annealing temperature now"), false);
  assert.equal(free("stop recording"), false);
  assert.equal(free("go to step 1"), true);
  assert.equal(free("the second step"), true);
  assert.equal(free("solvent 1 volume in step 2"), true); // the column's own number
  assert.equal(free("annealing temperature 130 for all samples"), false);
  assert.equal(free("rotation speed 3000 rpm"), false);
  assert.equal(free("step 2 solvent 1 volume 80 microlitres"), false);
  assert.equal(free("how I am going to do the current step is spin at three thousand"), false);
  assert.equal(free("what is the boiling point of ethanol"), false);
});

test("lead phrases are dropped, the step's own type next to its number too", () => {
  assert.equal(normalise("Hi sand, I want to know the material name"), "the material name");
  assert.equal(normalise("sand, can you tell me what is empty"), "what is empty");
  assert.deepEqual(parse("go to step 2, spin coating"), { kind: "action", action: "step", step: 2, words: "go to step 2 spin coating" });
  assert.equal(parse("go to step 2 spincoating").action, "step");
  assert.equal(parse("the spin coating step 2").action, "step");
  assert.equal(parse("I want to know the rotation speed in step 2, spin coating").column, "Rotation speed [rpm]");
  // another step's type next to the number is not understood: no guess
  assert.equal(parse("go to step 1 spin coating").kind, "unknown");
  // only right next to the number: the type elsewhere is a word of its own
  const pages = [...PAGES, { position: 3, label: "3: Evaporation", title: "3. Evaporation", sub: [], rows: [{ name: "Evaporation rate [A/s]", value: "1" }, { name: "Deposition rate check", value: "ok" }], unfilled: [] }];
  assert.equal(parseRequest("what is the evaporation rate in step 3", pages, 2).column, "Evaporation rate [A/s]");
  assert.equal(parseRequest("go to step 3, evaporation", pages, 2).action, "step");
  // a hyphen in the title, said with or without it
  const ozone = [...PAGES, { position: 7, label: "7: Cleaning UV-Ozone", title: "7. Cleaning UV-Ozone", sub: [], rows: [], unfilled: ["Time [minute]"] }];
  assert.equal(parseRequest("go to step 7 cleaning UV-Ozone", ozone, 2).action, "step");
  assert.equal(parseRequest("go to step 7 cleaning uv ozone", ozone, 2).action, "step");
});

test("words that only start a request look unfinished; understood ones are whole", () => {
  const unfinished = (text) => looksUnfinished(text, parseRequest(text, PAGES, 2));
  for (const text of ["Hi sand, I want to know", "hi sand, what is the", "hi sand, go to", "hi sand, step", "hi sand, what is empty in step"]) assert.equal(unfinished(text), true, text);
  for (const text of ["hi sand, hmm", "hi sand, what is the boiling point of ethanol", "go to step 3", "rotation speed"]) assert.equal(unfinished(text), false, text);
  // every word may start a request, but the grammar understands them: whole
  for (const text of ["hi sand, what is empty", "hi sand, what is the current step", "hi sand, which step is this", "hi sand, back", "hi sand, what is missing"]) assert.equal(unfinished(text), false, text);
  // understood, but no request ends on its last word
  for (const text of ["hi sand, what is", "hi sand, what is empty in"]) assert.equal(unfinished(text), true, text);
  // understood as "what is here?", but one opening word is a start; "in step" waits for its number
  for (const text of ["hi sand, what", "hi sand, what material name in step", "hi sand, what is empty for step"]) assert.equal(unfinished(text), true, text);
  // one word that is a command is whole; so is a step number heard as "to" or "for"
  for (const text of ["hi sand, back", "hi sand, next", "hi sand, go to step to", "hi sand, what is in step for"]) assert.equal(unfinished(text), false, text);
});
