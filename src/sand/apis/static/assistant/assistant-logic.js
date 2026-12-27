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
  const samples = chosen(request.samples);
  if (request.query !== "column" && request.query !== "which") return { kind: "query", query: request.query, step, ...samples };
  const page = pages.find((p) => p.position === step);
  if (!page) return { kind: "query", query: "step", step };
  if (request.query === "column" && request.anchor?.value) {
    const pointed = anchored(request, page);
    // nothing in the step holds the value: said so, not guessed
    if (!pointed) return { kind: "query", query: "nocolumn", step, said: request.anchor.value };
    const columns = [...new Set(pointed.map((p) => p.column))];
    // via: which column holds the value for which asked column, so the
    // answer for some samples can follow each sample's own row
    const via = { value: request.anchor.value, pairs: pointed };
    if (columns.length) return { kind: "query", query: "column", step, column: columns[0], ...(columns.length > 1 ? { more: columns.slice(1) } : {}), via, ...samples };
  }
  const column = matchColumn(request.column ?? "", headersOf(page));
  if (!column) return { kind: "query", query: "nocolumn", step, said: plain(request.column) };
  if (request.query === "which") return { kind: "query", query: "which", step, column, value: request.value ?? null };
  return { kind: "query", query: "column", step, column, ...samples };
}

// "Solvent 2 volume [uL]": its number 2, its name without it
const numberOf = (header) => plain(header).match(/\b\d+\b/)?.[0] ?? "";
const unnumbered = (header) =>
  plain(header)
    .replace(/\b\d+\b/g, " ")
    .replace(/\s+/g, " ")
    .trim();

// "The volume of the acetone": the columns of the step that hold the
// value (Solvent 1 name), and for each the asked column of its number
// (Solvent 1 volume). → [{holder, column}]; [] when a column holds the
// value but none of its number is the one asked; null when no column
// holds it.
function anchored(request, page) {
  const cells = page.cells ?? {};
  const holds = (header) => cells[header].values.some((v) => v.value !== null && sameValue(request.anchor.value, v.value, cells[header].unit));
  let holders = Object.keys(cells).filter(holds);
  if (!holders.length) return null;
  // "C60" is the column that holds C60, not the one with "C60+BCP"
  const squeezed = (text) => String(text).toLowerCase().replace(/\s+/g, "");
  const exactly = holders.filter((h) => cells[h].values.some((v) => v.value !== null && squeezed(v.value) === squeezed(request.anchor.value)));
  if (exactly.length) holders = exactly;
  // the column the reader named for the value, when it is among them
  const said = unnumbered(request.anchor.column ?? "");
  const named = holders.filter((h) => said && (unnumbered(h).includes(said) || said.includes(unnumbered(h))));
  if (named.length) holders = named;
  const asked = unnumbered(request.column ?? "");
  const found = [];
  for (const holder of holders) {
    const group = headersOf(page).filter((h) => h !== holder && numberOf(h) === numberOf(holder));
    const names = group.map(unnumbered);
    const hit = matchColumn(asked, names);
    if (hit) found.push({ holder, column: group[names.indexOf(hit)] });
  }
  return found;
}

// which samples a request is about, as the reader gave it; a list of
// numbers is one too
function chosen(samples) {
  if (Array.isArray(samples)) return samples.length ? { samples: { numbers: samples.filter(Number.isInteger) } } : {};
  return samples && typeof samples === "object" && Object.keys(samples).length ? { samples } : {};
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

// ---- questions about some samples. The pages hold each column's values
// by sheet row (page.cells), the first page each sample's row.

const MAX_GROUPS = 4; // different values said in one line

// "1 of subbatch 0" when the sheet's labels repeat across subbatches
const nameOf = (sample) => sample.name ?? sample.label;

// "4", "4–8", "1–3, 7 and 9": numbers in a row are said as a range
function labelsText(labels) {
  const unique = [...new Set(labels)];
  if (!unique.every((l) => /^\d+$/.test(l))) return (unique.length > 1 ? "samples " : "sample ") + listed(unique);
  const numbers = unique.map(Number).sort((a, b) => a - b);
  const runs = [];
  for (const n of numbers) {
    const last = runs[runs.length - 1];
    if (last && n === last[1] + 1) last[1] = n;
    else runs.push([n, n]);
  }
  const said = runs.flatMap(([from, to]) => (from === to ? [String(from)] : to === from + 1 ? [String(from), String(to)] : [from + "–" + to]));
  return (numbers.length > 1 ? "samples " : "sample ") + listed(said);
}

// units as they are said, by what they measure; times in seconds
const UNITS = [
  [["s", "sec", "secs", "second", "seconds"], "time", 1],
  [["min", "mins", "minute", "minutes"], "time", 60],
  [["h", "hr", "hour", "hours"], "time", 3600],
  [["°c", "c", "degree", "degrees", "degreecelsius", "degreescelsius", "celsius"], "°c", 1],
  [["rpm", "rounds", "rotationsperminute"], "rpm", 1],
  [["nm", "nanometer", "nanometers", "nanometre", "nanometres"], "nm", 1],
  [["mm", "millimeter", "millimeters"], "mm", 1],
  [["ul", "µl", "μl", "microliter", "microliters", "microlitre", "microlitres"], "ul", 1],
  [["ml", "milliliter", "milliliters"], "ml", 1],
  [["%", "percent"], "%", 1],
  [["mbar", "millibar"], "mbar", 1],
  [["bar"], "bar", 1],
];
const unitOf = (text) => UNITS.find(([names]) => names.includes(text.toLowerCase().replace(/[\s.]+/g, "")));

// A value as said and as the sheet writes it. A number by its value
// ("120 degrees" is 120), in the column's unit when a unit is said: "1
// minute" is 60 in a column of seconds, and is not 1. A unit that cannot
// be brought to the column's is no match. Text without case and spaces,
// the shorter one the start of the longer ("20 minutes" is "20min").
function sameValue(said, cell, unit = null) {
  const a = String(said).toLowerCase().replace(/\s+/g, "");
  const b = String(cell).toLowerCase().replace(/\s+/g, "");
  if (!/^-?\d+(\.\d+)?$/.test(b)) return a === b || (a.length > 1 && b.length > 1 && (a.startsWith(b) || b.startsWith(a)));
  const number = a.match(/^-?\d+(\.\d+)?/);
  if (!number) return false;
  const saidUnit = a.slice(number[0].length);
  if (!saidUnit || !unit) return Number(number[0]) === Number(b);
  const [from, to] = [unitOf(saidUnit), unitOf(unit)];
  if (!from || !to || from[1] !== to[1]) return saidUnit === unit.toLowerCase().replace(/\s+/g, "") && Number(number[0]) === Number(b);
  return Math.abs((Number(number[0]) * from[2]) / to[2] - Number(b)) < 1e-9;
}

// the sheet rows of a column that hold the value (null: that are empty)
function rowsWith(cell, value, all) {
  const rows = new Set();
  for (const v of cell.values) {
    if (value === null ? v.value !== null : v.value === null || !sameValue(value, v.value, cell.unit)) continue;
    for (const row of v.rows ?? all.map((s) => s.row)) rows.add(row);
  }
  return rows;
}

// the column a group of samples is named by: of the step given, else of
// the Experiment Info, else of the first step that has it
function whereCell(where, pages) {
  const order = [pages.find((p) => p.position === where.step), pages[0], ...pages].filter(Boolean);
  for (const page of order) {
    const column = matchColumn(where.column, Object.keys(page.cells ?? {}));
    if (column) return page.cells[column];
  }
  return null;
}

// The samples a request is about → {samples: [{label, row}], none: what
// was asked and is not in the sheet}. null: the pages do not know the
// samples' rows.
function pick(chosen, pages) {
  const all = pages[0]?.samples ?? [];
  if (!all.length) return null;
  if (chosen.these) return { samples: chosen.these, none: [] };
  const none = [];
  let named = null;
  const add = (list) => {
    named = named ?? new Set();
    for (const sample of list) named.add(sample);
  };
  for (const n of chosen.numbers ?? []) {
    const hit = all.filter((s) => s.label === String(n));
    if (hit.length) add(hit);
    else none.push("no sample " + n);
  }
  for (const [from, to] of chosen.ranges ?? []) {
    const hit = all.filter((s) => Number(s.label) >= from && Number(s.label) <= to);
    if (hit.length) add(hit);
    else none.push("no samples " + from + "–" + to);
  }
  if (chosen.first) add(all.slice(0, chosen.first));
  if (chosen.last) add(all.slice(-chosen.last));
  let group = null;
  if (chosen.where) {
    const cell = whereCell(chosen.where, pages);
    const rows = cell ? rowsWith(cell, chosen.where.value, all) : new Set();
    group = all.filter((s) => rows.has(s.row));
    if (!group.length) none.push("no sample with " + plain(chosen.where.column) + " " + chosen.where.value);
  }
  // a group and numbers: the samples in both ("of the first ten, the 20min ones")
  const picked = named && group ? group.filter((s) => named.has(s)) : (group ?? (named ? all.filter((s) => named.has(s)) : chosen.all ? all : []));
  return { samples: picked, none };
}

// a column's value in one sheet row: "100 °C", "not filled"
function valueAt(cell, row) {
  const values = (cell?.values ?? []).filter((v) => v.value !== null && (!v.rows || v.rows.includes(row)));
  if (!values.length) return "not filled";
  return [...new Set(values.map((v) => v.value))].join(" / ") + (cell.unit ? " " + cell.unit : "");
}

// The asked column's value for one sample when the column is pointed at
// by a value ("the acetone's volume"): of the columns next to those that
// hold the value in this sample's row.
function viaAt(via, cells, row) {
  const holds = (cell) => cell.values.some((v) => v.value !== null && sameValue(via.value, v.value, cell.unit) && (!v.rows || v.rows.includes(row)));
  const here = via.pairs.filter((p) => holds(cells[p.holder]));
  if (!here.length) return "no " + via.value;
  return [...new Set(here.map((p) => valueAt(cells[p.column], row)))].join(" / ");
}

// "samples 1–3: 100 °C; samples 4–6: 120 °C": the samples by their value
function byValue(samples, valueOf) {
  const groups = new Map();
  for (const sample of samples) {
    const value = valueOf(sample.row);
    groups.set(value, [...(groups.get(value) ?? []), nameOf(sample)]);
  }
  const parts = [...groups].map(([value, labels]) => labelsText(labels) + ": " + value);
  const more = parts.length - MAX_GROUPS;
  return more > 0 ? [...parts.slice(0, MAX_GROUPS), "and " + more + " more values"] : parts;
}

// The answer for the samples asked, or null when the pages do not hold
// the sheet by sample (then the answer is for the column as a whole).
function sampleAnswer(request, page, pages, name) {
  const picked = pick(request.samples, pages);
  if (!picked) return null;
  const { samples, none } = picked;
  const facts = [];
  if (!samples.length) return { text: name + ": " + (none.length ? none.join("; ") : "no such samples") + ".", facts };
  const who = labelsText(samples.map(nameOf));
  const rest = none.length ? "; " + none.join("; ") : "";
  const cells = page.cells ?? {};
  if (request.query === "column") {
    const valueOf = request.via ? (row) => viaAt(request.via, cells, row) : (row) => valueAt(cells[request.column], row);
    // pointed at by a value, the column's number may differ by sample
    const asked = request.via && request.more ? unnumbered(request.column) + " of the " + request.via.value : plain(request.column);
    return { text: name + ", " + asked + ": " + byValue(samples, valueOf).join("; ") + rest + ".", facts };
  }
  const empty = (column) => samples.some((s) => valueAt(cells[column], s.row) === "not filled");
  if (request.query === "empty") {
    const open = [...Object.keys(cells).filter(empty), ...page.unfilled].map(plain);
    const text = open.length ? open.length + " not filled: " + open.join(", ") : "everything is filled";
    return { text: name + ", " + who + ": " + text + rest + ".", facts };
  }
  // what the step holds for them
  const values = (column) => [...new Set(samples.map((s) => valueAt(cells[column], s.row)))].filter((v) => v !== "not filled");
  const filled = Object.keys(cells)
    .filter((column) => values(column).length)
    .map((column) => plain(column) + " " + values(column).join(" / "));
  return { text: name + ", " + who + ": " + (filled.length ? filled.join("; ") : "nothing is filled") + rest + ".", facts };
}

// which samples have the value in the column (null: have it empty)
function whichAnswer(request, page, pages, name) {
  const all = pages[0]?.samples ?? [];
  const cell = page.cells?.[request.column];
  const asked = name + ", " + plain(request.column) + (request.value === null ? " not filled" : " " + request.value);
  if (!all.length) return null;
  // a column no sample has a value in is empty for all
  const rows = cell ? rowsWith(cell, request.value, all) : new Set(request.value === null ? all.map((s) => s.row) : []);
  if (request.value === null && cell) for (const s of all) if (valueAt(cell, s.row) === "not filled") rows.add(s.row);
  const hit = all.filter((s) => rows.has(s.row));
  if (!hit.length) return { text: asked + ": no sample.", facts: [] };
  const count = hit.length === all.length ? "all " + hit.length + " samples" : labelsText(hit.map(nameOf)) + (hit.length > 1 ? " (" + hit.length + ")" : "");
  return { text: asked + ": " + count + ".", facts: [] };
}

// The answer to a query, from the pages, with the facts it states:
// {step, name, value} for each value, so a caller can check them.
export function answer(request, pages) {
  const page = pages.find((p) => p.position === request.step);
  if (!page) return noSuchStep(request.step, pages);
  const name = stepName(page);
  // Pointed at by a value that only some samples hold, or hold in
  // different columns: answered for the samples that hold it, each
  // from its own row, never with the columns' other values.
  if (request.via && !request.samples && pages[0]?.samples?.length) {
    const cells = page.cells ?? {};
    const holding = pages[0].samples.filter((s) => viaAt(request.via, cells, s.row) !== "no " + request.via.value);
    if (request.more || holding.length < pages[0].samples.length) request = { ...request, samples: { these: holding } };
  }
  if (request.samples && ["column", "empty", "step"].includes(request.query)) {
    const some = sampleAnswer(request, page, pages, name);
    if (some) return some;
  }
  switch (request.query) {
    case "which":
      return whichAnswer(request, page, pages, name) ?? { text: UNCLEAR, facts: [] };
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
      if (request.more) {
        // the value is next to more than one column: each is said
        const each = [request.column, ...request.more].map((column) => answer({ ...request, column, more: undefined }, pages));
        const texts = each.map((a, i) => (i ? a.text.slice(name.length + 2) : a.text));
        return { text: texts.join(" "), facts: each.flatMap((a) => a.facts) };
      }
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
