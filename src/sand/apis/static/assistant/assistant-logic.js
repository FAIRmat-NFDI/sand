// What the assistant does with a request the reader named (a language
// model, services/assistant_reader.py): the check against the sheet, and
// the answer. The model names the step and the column; every value said
// comes from the lab view's pages (lab-logic.js labPages), with the
// facts it used, so a caller can check them against the sheet. Pure
// functions: tested with node.

const SOME_EMPTY = " · some empty"; // as lab-logic.js ends a partly filled value

// Why sand does nothing. Short: the user reads them in the middle of
// an experiment.
export const UNCLEAR = "Sorry, I did not understand.";
export const OUT_OF_SCOPE = "Sorry, I cannot do that.";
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
// it. A column the step does not have is said so, never answered with
// another step's value. A step the sheet does not have is kept, the
// answer says so. A step number whose type is not the one the reader
// gave with it is a reading gone wrong: nothing is done.
export function checkRequest(request, pages, index) {
  const current = pages[index]?.position ?? 0;
  if (misnamed(request, pages)) return { kind: "unknown" };
  if (request.kind === "action") return request.action === "step" ? { kind: "action", action: "step", step: request.step } : request;
  if (request.kind !== "query") return request.why ? { kind: request.kind, why: request.why } : { kind: request.kind };
  if (request.query === "samples") return { kind: "query", query: "samples", step: 0 };
  if (request.query === "where") return { kind: "query", query: "where", step: current };
  const step = Number.isInteger(request.step) ? request.step : current;
  if (request.query !== "column") return { kind: "query", query: request.query, step };
  const page = pages.find((p) => p.position === step);
  if (!page) return { kind: "query", query: "step", step };
  const column = matchColumn(request.column ?? "", headersOf(page));
  const samples = Array.isArray(request.samples) ? request.samples.filter(Number.isInteger) : [];
  if (column) return { kind: "query", query: "column", step, column, ...(samples.length ? { samples } : {}) };
  return { kind: "query", query: "nocolumn", step, said: plain(request.column) };
}

const typeOf = (title) => plain(title.replace(/^\d+[.:]\s*/, ""));

// the reader's step number and the type it read for it disagree
function misnamed(request, pages) {
  if (!request.name || !Number.isInteger(request.step)) return false;
  const page = pages.find((p) => p.position === request.step);
  if (!page) return false;
  const have = typeOf(page.title);
  const said = typeOf(request.name);
  return Boolean(said) && !have.includes(said) && !said.includes(have);
}

// the line for a request that is none sand knows
export function sorryLine(request) {
  if (request.why === "outside") return OUT_OF_SCOPE;
  return UNCLEAR;
}

function stepName(page) {
  return page.position === 0 ? page.title : "Step " + page.position + ", " + page.title.replace(/^\d+[.:]\s*/, "");
}

function noSuchStep(step, pages) {
  const last = pages[pages.length - 1]?.position ?? 0;
  return { text: "No step " + step + ". The last is " + last + ".", facts: [] };
}

const listed = (items) => (items.length > 1 ? items.slice(0, -1).join(", ") + " and " + items[items.length - 1] : items[0]);

// A column's value for the samples asked ("sample 4: 100 °C; sample 5:
// 120 °C", or "samples 4 and 5: 100 °C" when it is the same), from the
// page's cells. null: the page does not hold them by sample.
function ofSamples(request, page, pages) {
  const cells = page.cells?.[request.column];
  const rows = pages[0]?.samples;
  if (!rows?.length) return null;
  const valueOf = (number) => {
    const at = rows.filter((r) => r.label === String(number)).map((r) => r.row);
    if (!at.length) return null;
    const values = (cells?.values ?? []).filter((v) => v.value !== null && (!v.rows || at.some((row) => v.rows.includes(row))));
    if (!values.length) return "not filled";
    return [...new Set(values.map((v) => v.value))].join(" / ") + (cells.unit ? " " + cells.unit : "");
  };
  const asked = request.samples.map((number) => ({ number, value: valueOf(number) }));
  const none = asked.filter((a) => a.value === null).map((a) => a.number);
  const found = asked.filter((a) => a.value !== null);
  const parts = [];
  if (found.length > 1 && found.every((a) => a.value === found[0].value)) {
    parts.push("samples " + listed(found.map((a) => a.number)) + ": " + found[0].value);
  } else parts.push(...found.map((a) => "sample " + a.number + ": " + a.value));
  if (none.length) parts.push("no sample " + listed(none));
  return parts.join("; ");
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
    case "nocolumn":
      return { text: name + " has no " + request.said + ".", facts: [] };
    case "column": {
      const some = request.samples?.length ? ofSamples(request, page, pages) : null;
      if (some) return { text: name + ", " + plain(request.column) + ": " + some + ".", facts: [] };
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
