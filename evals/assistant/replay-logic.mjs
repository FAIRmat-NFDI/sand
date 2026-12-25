// Replays labelled pieces of a live transcript through the assistant's
// grammar and scores what it would have done. Pure: tested with node.
// The decisions mirror onPiece/followUp in assistant.js (wake word,
// unsure + unknown is silent, the follow-up window): keep them in sync.

import { parseRequest, valueFree } from "../../src/sand/apis/static/assistant/assistant-logic.js";
import { requestsIn } from "../../src/sand/apis/static/assistant/wake-logic.js";
import { stopSaidIn } from "../../src/sand/apis/static/voice/commands.js";

const FOLLOW_UP_S = 15;

// the step shown after a taken page action, as the lab view moves
function shownAfter(request, pages, index) {
  if (request.kind !== "action") return index;
  if (request.action === "step") {
    const i = pages.findIndex((p) => p.position === request.step);
    return i < 0 ? index : i;
  }
  if (request.action === "next") return Math.min(index + 1, pages.length - 1);
  if (request.action === "previous") return Math.max(index - 1, 0);
  return index;
}

// pieces: [{text, at?}] in order (`at` in seconds; without it, every
// piece is inside the window of the one before); `index` the step shown
// at the start → what sand would take: [{piece, words, request, why}]
export function decide(pieces, pages, index) {
  const taken = [];
  let pending = false;
  let repliedAt = null; // seconds, or true when the piece had no time
  for (const piece of pieces) {
    const text = piece.text;
    const at = piece.at ?? null;
    const wasPending = pending;
    const found = requestsIn(text, pending);
    pending = found.pending;
    const inWindow = repliedAt !== null && (at === null || repliedAt === true || at - repliedAt < FOLLOW_UP_S);
    const plain = !found.requests.length && !wasPending && !found.pending && !stopSaidIn(text);
    if (plain && inWindow) {
      const request = parseRequest(text, pages, index);
      if (valueFree(request, pages)) {
        taken.push({ piece: text, words: text, request, why: "follow-up window" });
        repliedAt = at ?? true;
        index = shownAfter(request, pages, index);
      }
      continue;
    }
    for (const { words, sure } of found.requests) {
      const request = parseRequest(words, pages, index);
      if (!sure && request.kind === "unknown") continue;
      taken.push({ piece: text, words, request, why: sure ? "wake word" : "unsure wake word" });
      repliedAt = at ?? true;
      index = shownAfter(request, pages, index);
    }
  }
  return taken;
}

// the header a label names, the unit aside: "Rotation speed" is
// "Rotation speed [rpm]"
const noUnit = (name) => name.toLowerCase().replace(/\s*\[.*$/, "").trim();
const sameColumn = (header, label) => Boolean(header && label) && noUnit(header) === noUnit(label);

// one expected request against one taken: the mismatches, [] when right
function differences(expect, got) {
  const out = [];
  if (got.kind !== expect.kind) return [`kind ${got.kind}, expected ${expect.kind}`];
  if (expect.action && got.action !== expect.action) out.push(`action ${got.action}, expected ${expect.action}`);
  if (expect.query && got.query !== expect.query) out.push(`query ${got.query}, expected ${expect.query}`);
  if (expect.step !== undefined && got.step !== expect.step) out.push(`step ${got.step}, expected ${expect.step}`);
  if (expect.column && !sameColumn(got.column, expect.column)) out.push(`column ${got.column ?? "none"}, expected ${expect.column}`);
  return out;
}

// Each expected request paired with a taken one: the first free one it
// fully matches, else the first free one of its kind, else none. All
// full matches are made first, so a missed request never takes the
// match of a later one. What is left over on the taken side was
// dictation taken by mistake. → {pairs: [{want, got}], extra: [got]}
export function align(expected, taken) {
  const free = [...taken];
  const pairs = expected.map((want) => ({ want, got: null }));
  const pair = (fits) => {
    for (const p of pairs) {
      if (p.got) continue;
      const i = free.findIndex((got) => got && fits(p.want, got.request));
      if (i < 0) continue;
      p.got = free[i];
      free[i] = null;
    }
  };
  pair((want, request) => !differences(want, request).length);
  pair((want, request) => request.kind === want.kind);
  return { pairs, extra: free.filter(Boolean) };
}

// A case: {id, heard: [string | {text, at}], expect: null | object |
// [object], known?: "#321"} (a miss we know of: counted, listed, not a
// failure). → {id, expected, taken, pairs, extra, misses: [string], known}
export function judge(kase, pages, index) {
  const pieces = kase.heard.map((p) => (typeof p === "string" ? { text: p } : p));
  const expected = kase.expect === null || kase.expect === undefined ? [] : [kase.expect].flat();
  const taken = decide(pieces, pages, index);
  const { pairs, extra } = align(expected, taken);
  const misses = [];
  pairs.forEach(({ want, got }, i) => {
    if (!got) misses.push(`request ${i + 1} not noticed: ${JSON.stringify(want)}`);
    else for (const d of differences(want, got.request)) misses.push(`request ${i + 1}: ${d}`);
  });
  for (const got of extra) misses.push(`took dictation as a request: "${got.words}" (${got.request.kind})`);
  return { id: kase.id, expected, taken, pairs, extra, misses, known: kase.known ?? "" };
}

// the cases whose misses are not known: the run fails on them
export const failures = (judged) => judged.filter((j) => j.misses.length && !j.known);

// the measures over all cases, as counts
export function score(judged) {
  const s = { cases: judged.length, expected: 0, noticed: 0, taken: 0, right: 0, steps: 0, stepsRight: 0, columns: 0, columnsRight: 0, dictationTaken: 0 };
  for (const j of judged) {
    s.expected += j.expected.length;
    s.taken += j.taken.length;
    s.dictationTaken += j.extra.length;
    for (const { want, got } of j.pairs) {
      if (!got) continue;
      s.noticed += 1;
      const diff = differences(want, got.request);
      if (!diff.length) s.right += 1;
      if (want.step !== undefined) {
        s.steps += 1;
        if (got.request.step === want.step) s.stepsRight += 1;
      }
      if (want.column) {
        s.columns += 1;
        if (sameColumn(got.request.column, want.column)) s.columnsRight += 1;
      }
    }
  }
  return s;
}

const pct = (a, b) => (b ? `${a} of ${b} (${Math.round((100 * a) / b)} %)` : "none");

export function report(judged) {
  const s = score(judged);
  const lines = [
    "| Measure | Meaning | Result |",
    "|---|---|---|",
    `| Request recall | real requests sand noticed | ${pct(s.noticed, s.expected)} |`,
    `| Request precision | times sand acted on a real request | ${pct(s.taken - s.dictationTaken, s.taken)} |`,
    `| Right answer | noticed requests understood in full | ${pct(s.right, s.noticed)} |`,
    `| Step accuracy | the step meant, when one was | ${pct(s.stepsRight, s.steps)} |`,
    `| Column accuracy | the column meant, when one was | ${pct(s.columnsRight, s.columns)} |`,
    "",
  ];
  const missed = judged.filter((j) => j.misses.length);
  lines.push(missed.length ? `${missed.length} of ${s.cases} cases with a miss:` : `No misses in ${s.cases} cases.`);
  for (const j of missed) for (const m of j.misses) lines.push(`- ${j.id}: ${m}${j.known ? ` (known: ${j.known})` : ""}`);
  return lines.join("\n");
}

// An assistant event file (sheet_edit/event-assistant-*.json) → a case
// to label: the pieces as heard, the step shown when the recording
// started (its label's number; Experiment Info is 0), what sand did,
// `expect` left to fill.
export function caseFromEvent(event, id) {
  const label = event.step_label ?? "";
  return {
    id,
    step_label: label,
    shown: Number(/^(\d+)/.exec(label)?.[1] ?? 0),
    heard: (event.heard ?? []).map((h) => ({ text: h.text, at: h.at })),
    did: (event.requests ?? []).map((r) => ({ at: r.at, words: r.words, taken: r.taken, kind: r.parsed?.kind, reply: r.reply, why: r.why })),
    expect: "FILL: null, or {kind, action|query, step, column}, or a list of them",
  };
}
