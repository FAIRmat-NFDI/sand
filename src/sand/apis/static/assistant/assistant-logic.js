// What the assistant does with a request the reader named (a language
// model, services/assistant_reader.py): the check against the sheet, and
// the answer. The model names the step and the column; every value said
// comes from the lab view's pages (lab-logic.js labPages), with the
// facts it used, so a caller can check them against the sheet. Pure
// functions: tested with node.

const SOME_EMPTY = " · some empty"; // as lab-logic.js ends a partly filled value

// Why sand does nothing, said so the user knows what to do next.
const CAN = 'Try "go to step 5", "what is the thickness in step 9" or "what is empty".';
export const UNCLEAR = "Sorry, I did not understand that. " + CAN;
export const OUT_OF_SCOPE = "Sorry, I cannot do that. I can show a step, read a value of this sheet, and say what is empty.";
export const NO_EDIT = "I do not change the sheet myself. What you said stays in your note, and the change is proposed after the recording.";
export const UNFINISHED = "Sorry, I did not catch the rest.";
export const FAILED = "Sorry, I cannot answer right now.";

// a column header as said: no unit, no punctuation
function plain(header) {
  return header
    .toLowerCase()
    .replace(/\[.*?\]/g, " ")
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function editDistance(a, b) {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
  }
  return d[a.length][b.length];
}

const MATCH = 0.75; // of the longer string's characters agree

const digits = (text) => (text.match(/\d+/g) || []).join(" ");
const subset = (a, b) => a.every((w) => b.includes(w));

// Exact name: 3. The user said some of the header's words ("material"
// for "Material name"): 2. The user said more words than the header
// ("sub batch" for "Batch"): 0.8, so a close other header ("Subbatch",
// 0.89) wins. Else by edit distance. A header with another number
// ("Solvent 1 name" for "solvent 2 name") never matches.
function score(want, have) {
  if (have === want) return 3;
  if (digits(want) && digits(have) && digits(want) !== digits(have)) return 0;
  const w = want.split(" ");
  const h = have.split(" ");
  // no number said: "Material name" before "Material name 1"
  const numbered = !digits(want) && digits(have) ? 0.1 : 0;
  if (subset(w, h)) return 2 - numbered;
  if (subset(h, w)) return 0.8 - numbered;
  return 1 - editDistance(have, want) / Math.max(have.length, want.length);
}

// The sheet's header the user meant, or null: the best score, if good
// enough and not shared with another header.
export function matchColumn(said, headers) {
  const want = plain(said);
  if (!want) return null;
  const scored = headers.map((header) => ({ header, score: score(want, plain(header)) }));
  scored.sort((a, b) => b.score - a.score);
  const [best, next] = scored;
  if (!best || best.score < MATCH) return null;
  if (next && next.score === best.score && plain(next.header) !== plain(best.header)) return null;
  return best.header;
}

function headersOf(page) {
  return [...page.rows.map((r) => r.name), ...page.unfilled];
}

// The sheet as the reader gets it: the steps and their columns' names,
// no values.
export function sheetOutline(pages) {
  return pages.map((page) => ({ position: page.position, title: page.title, sub: page.sub, columns: headersOf(page) }));
}

// The reader's request, checked against the sheet: the step it means
// (the shown one when it names none), the column as the sheet writes
// it. A column the step does not have is answered with the steps that
// do have it, never with another step's value; one no step has, with
// the columns the step does have. A step the sheet does not have is
// kept, the answer says so.
export function checkRequest(request, pages, index) {
  const current = pages[index]?.position ?? 0;
  if (request.kind === "action") return request;
  if (request.kind !== "query") return request.why ? { kind: request.kind, why: request.why } : { kind: request.kind };
  if (request.query === "samples") return { kind: "query", query: "samples", step: 0 };
  if (request.query === "where") return { kind: "query", query: "where", step: current };
  const step = Number.isInteger(request.step) ? request.step : current;
  if (request.query !== "column") return { kind: "query", query: request.query, step };
  const page = pages.find((p) => p.position === step);
  if (!page) return { kind: "query", query: "step", step };
  const column = matchColumn(request.column ?? "", headersOf(page));
  if (column) return { kind: "query", query: "column", step, column };
  // not in this step: the steps that have it, so the user can ask again
  const elsewhere = pages.filter((p) => matchColumn(request.column ?? "", headersOf(p))).map((p) => p.position);
  return { kind: "query", query: "elsewhere", step, said: plain(request.column), elsewhere };
}

const MANY = 8; // columns said in one line

// the line for a request that is none sand knows
export function sorryLine(request) {
  if (request.why === "edit") return NO_EDIT;
  if (request.why === "outside") return OUT_OF_SCOPE;
  return UNCLEAR;
}

function stepName(page) {
  return page.position === 0 ? page.title : "Step " + page.position + ", " + page.title.replace(/^\d+[.:]\s*/, "");
}

function noSuchStep(step, pages) {
  const last = pages[pages.length - 1]?.position ?? 0;
  return { text: "There is no step " + step + ". The last step is " + last + ".", facts: [] };
}

// The answer to a query, from the pages, with the facts it states:
// {step, name, value} for each value, so a caller can check them.
export function answer(request, pages) {
  const page = pages.find((p) => p.position === request.step);
  if (!page) return noSuchStep(request.step, pages);
  const name = stepName(page);
  switch (request.query) {
    case "where":
      return { text: name + ".", facts: [{ step: page.position, name: "title", value: page.title }] };
    case "samples": {
      const text = page.sub[0] || "No sample count in the sheet.";
      return { text: text + ".", facts: [{ step: 0, name: "samples", value: page.sub[0] ?? null }] };
    }
    case "step": {
      // what the step holds: every filled value, the empty ones counted
      const said = (r) => plain(r.name) + " " + (r.partly ? r.value.replace(SOME_EMPTY, ", empty for some samples") : r.value);
      const filled = page.rows.length ? page.rows.map(said).join("; ") + "." : "Nothing is filled.";
      const open = page.unfilled.length ? " " + page.unfilled.length + " not filled." : "";
      return {
        text: [name, ...page.sub].join(", ") + ": " + filled + open,
        facts: [{ step: page.position, name: "title", value: page.title }, ...page.rows.map((r) => ({ step: page.position, name: r.name, value: r.value }))],
      };
    }
    case "empty": {
      const partly = page.rows.filter((r) => r.partly);
      if (!page.unfilled.length && !partly.length) return { text: name + ": everything is filled.", facts: [] };
      const parts = [];
      if (page.unfilled.length) parts.push(page.unfilled.length + " not filled: " + page.unfilled.map(plain).join(", "));
      if (partly.length) parts.push(partly.length + " for some samples only: " + partly.map((r) => plain(r.name)).join(", "));
      return {
        text: name + ": " + parts.join("; ") + ".",
        facts: [
          ...page.unfilled.map((h) => ({ step: page.position, name: h, value: null })),
          ...partly.map((r) => ({ step: page.position, name: r.name, value: r.value })),
        ],
      };
    }
    case "elsewhere": {
      const where = request.elsewhere.map((n) => (n === 0 ? "the Experiment Info" : "step " + n));
      const list = where.length > 1 ? where.slice(0, -1).join(", ") + " and " + where[where.length - 1] : where[0];
      if (list) return { text: name + " has no " + request.said + ". It is in " + list + ".", facts: [] };
      // in no step: what this one has, so the user can say it again
      const has = headersOf(page).map(plain);
      const shown = has.slice(0, MANY).join(", ") + (has.length > MANY ? " and " + (has.length - MANY) + " more" : "");
      return { text: "I did not find \"" + request.said + "\" in " + name + "." + (has.length ? " It has: " + shown + "." : ""), facts: [] };
    }
    case "column": {
      const row = page.rows.find((r) => r.name === request.column);
      if (!row) {
        return { text: name + ", " + plain(request.column) + ": not filled yet.", facts: [{ step: page.position, name: request.column, value: null }] };
      }
      const value = row.partly ? row.value.replace(SOME_EMPTY, ", empty for some samples") : row.value;
      return { text: name + ", " + plain(row.name) + ": " + value + ".", facts: [{ step: page.position, name: row.name, value: row.value }] };
    }
    default:
      return { text: OUT_OF_SCOPE, facts: [] };
  }
}

// Every stated value is in the sheet. Trivial for answers this module
// writes; the check a model's answer has to pass later.
export function grounded(facts, pages) {
  return facts.every((f) => {
    const page = pages.find((p) => p.position === f.step);
    if (!page) return false;
    if (f.name === "title") return page.title === f.value;
    if (f.name === "samples") return f.step === 0 && page.sub[0] === f.value;
    if (f.value === null) return page.unfilled.includes(f.name);
    return page.rows.some((r) => r.name === f.name && r.value === f.value);
  });
}

// the chat panel's line for a page action
export function feedbackLine(request) {
  switch (request.action) {
    case "next":
      return "→ next step";
    case "previous":
      return "→ previous step";
    case "step":
      return "→ step " + request.step;
    default:
      return "";
  }
}
