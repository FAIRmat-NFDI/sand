// What the assistant does with a request the reader named (a language
// model, services/assistant_reader.py): the check against the sheet, and
// the answer. The model names the step and the column; every value said
// comes from the lab view's pages (lab-logic.js labPages). Pure
// functions: tested with node.

import { INFO_STEP, isStepRef, pageOf, stepOf } from "../lab-logic.js";
import { headersOf, matchColumn, plain } from "./columns-logic.js";
import { anchored, rowAnswer } from "./samples-logic.js";

const SOME_EMPTY = " · some empty"; // as lab-logic.js ends a partly filled value

// Why sand does nothing. Short: the user reads them in the middle of
// an experiment.
export const UNCLEAR = "Sorry, I did not understand.";
export const OUT_OF_SCOPE = "Sorry, I cannot do that.";
export const UNFINISHED = "Sorry, I did not catch the rest.";
export const FAILED = "Sorry, I cannot answer right now.";

// The sheet as the reader gets it: the steps and their columns' names,
// no values.
export function sheetOutline(pages) {
  return pages.map((page) => ({ position: page.position, title: page.title, sub: page.sub, columns: headersOf(page) }));
}

// The reader's request, checked against the sheet: the step it means
// (the shown one when it names none), the column as the sheet writes
// it. A column the step does not have is said so, never answered with
// another step's value. A step the sheet does not have is kept, the
// answer says so. A step number whose type is not the one the reader
// gave with it is a reading gone wrong: nothing is done.
//
// A column asked by the value next to it ("the volume of the acetone")
// has no one column: {asked, via: {value, pairs: [{holder, column}]}},
// answered row by row (samples-logic.js).
export function checkRequest(request, pages, index) {
  const current = pages[index] ? stepOf(pages[index]) : INFO_STEP;
  if (misnamed(request, pages)) return { kind: "unknown" };
  if (request.kind === "action") return request.action === "step" ? { kind: "action", action: "step", step: request.step } : request;
  if (request.kind !== "query") return request.why ? { kind: request.kind, why: request.why } : { kind: request.kind };
  if (request.query === "samples") return { kind: "query", query: "samples", step: INFO_STEP };
  if (request.query === "where") return { kind: "query", query: "where", step: current };
  const step = isStepRef(request.step) ? request.step : current;
  const samples = chosen(request.samples);
  if (request.query !== "column" && request.query !== "which") return { kind: "query", query: request.query, step, ...samples };
  const page = pageOf(step, pages);
  if (!page) return { kind: "query", query: "step", step };
  const asked = request.column ?? "";
  const nocolumn = (said) => ({ kind: "query", query: "nocolumn", step, said });
  if (request.query === "column" && request.anchor?.value) {
    const pairs = anchored(asked, request.anchor, page);
    // the value is not in the step, or nothing asked is next to it:
    // said so, never answered from another column
    if (!pairs) return nocolumn(request.anchor.value);
    if (!pairs.length) return nocolumn(plain(asked) + " for " + request.anchor.value);
    return { kind: "query", query: "column", step, asked, via: { value: request.anchor.value, pairs }, ...samples };
  }
  const column = matchColumn(asked, headersOf(page));
  if (!column) return nocolumn(plain(asked));
  if (request.query === "which") return { kind: "query", query: "which", step, column, value: request.value ?? null };
  return { kind: "query", query: "column", step, column, ...samples };
}

// which samples a request is about, as the reader gave it
function chosen(samples) {
  return samples && typeof samples === "object" && !Array.isArray(samples) && Object.keys(samples).length ? { samples } : {};
}

const typeOf = (title) => plain(title.replace(/^\d+[.:]\s*/, ""));

// the reader's step number and the type it read for it disagree
function misnamed(request, pages) {
  if (!request.name || !isStepRef(request.step)) return false;
  const page = pageOf(request.step, pages);
  if (!page) return false;
  const have = typeOf(page.title);
  const said = typeOf(request.name);
  return Boolean(said) && !have.includes(said) && !said.includes(have);
}

// the line when a step action has nowhere to go (decide-logic.js
// pageAsked gave -1): the ends of the steps, or the Experiment Info
export function stopLine(request, pages, index) {
  if (request.action === "next") return "This is the last step.";
  if (request.action === "previous") return pages[index]?.position === 0 ? "This is the Experiment Info, before the first step." : "This is the first step.";
  return answer({ query: "step", step: request.step }, pages);
}

// the line for a request that is none sand knows
export function sorryLine(request) {
  return request.why === "outside" ? OUT_OF_SCOPE : UNCLEAR;
}

function stepName(page) {
  return page.position === 0 ? page.title : "Step " + page.position + ", " + page.title.replace(/^\d+[.:]\s*/, "");
}

// a column of the step as a whole: its value, "100 / 120 °C" for many
function wholeColumn(column, page, name) {
  const row = page.rows.find((r) => r.name === column);
  if (!row) return name + ", " + plain(column) + ": not filled yet.";
  return name + ", " + plain(row.name) + ": " + (row.partly ? row.value.replace(SOME_EMPTY, ", empty for some samples") : row.value) + ".";
}

// no page for the step asked: which steps there are, or none
function noSuchStep(step, pages) {
  if (step === INFO_STEP) return "There is no Experiment Info page.";
  const last = pages.filter((p) => p.position > 0).pop();
  return "No step " + step + (last ? ". The last is " + last.position + "." : ". The sheet has no steps.");
}

// The answer to a checked query, from the pages.
export function answer(request, pages) {
  const page = pageOf(request.step, pages);
  if (!page) return noSuchStep(request.step, pages);
  const name = stepName(page);
  const byRow = rowAnswer(request, page, pages, name, (column) => wholeColumn(column, page, name));
  if (byRow) return byRow;
  switch (request.query) {
    case "where":
      return name + ".";
    case "samples":
      return (page.sub[0] || "No sample count in the sheet") + ".";
    case "step": {
      // what the step holds: every filled value, the empty ones counted
      const said = (r) => plain(r.name) + " " + (r.partly ? r.value.replace(SOME_EMPTY, ", empty for some samples") : r.value);
      const filled = page.rows.length ? page.rows.map(said).join("; ") + "." : "Nothing is filled.";
      const open = page.unfilled.length ? " " + page.unfilled.length + " not filled." : "";
      return [name, ...page.sub].join(", ") + ": " + filled + open;
    }
    case "empty": {
      const partly = page.rows.filter((r) => r.partly);
      if (!page.unfilled.length && !partly.length) return name + ": everything is filled.";
      const parts = [];
      if (page.unfilled.length) parts.push(page.unfilled.length + " not filled: " + page.unfilled.map(plain).join(", "));
      if (partly.length) parts.push(partly.length + " for some samples only: " + partly.map((r) => plain(r.name)).join(", "));
      return name + ": " + parts.join("; ") + ".";
    }
    case "nocolumn":
      return name + " has no " + request.said + ".";
    case "column":
      return wholeColumn(request.column, page, name);
    default:
      // "which" when the pages do not hold the sheet by row
      return UNCLEAR;
  }
}

// what is spoken of the replies to one utterance: the answers to its
// questions, and a repeat, also "nothing to repeat" (the user did not
// hear; a step change beeps, a refusal is read in the chat)
export function toSpeak(done) {
  return done.filter((d) => (d.ok && d.request.kind === "query") || d.request.action === "repeat").map((d) => d.reply).join(" ");
}

export const NOTHING_TO_REPEAT = "Nothing to repeat yet.";

// "repeat": the last answer again, or that there is none
export function repeatLine(lastAnswer) {
  return lastAnswer ? { reply: lastAnswer, ok: true } : { reply: NOTHING_TO_REPEAT, ok: false };
}

// the chat panel's line for a page action
export function feedbackLine(request) {
  switch (request.action) {
    case "next":
      return "→ next step";
    case "previous":
      return "→ previous step";
    case "step":
      return request.step === INFO_STEP ? "→ Experiment Info" : "→ step " + request.step;
    default:
      return "";
  }
}
