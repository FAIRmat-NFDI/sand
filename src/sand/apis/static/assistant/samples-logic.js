// Questions about some samples, and about a column pointed at by the
// value next to it. Both are answered row by row: the pages hold each
// column's values with their sheet rows (page.cells: {name: {unit, type,
// values: [{value, rows}]}}, rows null = every sample), the first page
// each sample's row (samples: [{label, name, subbatch, row}]). The reader names
// samples and values as they were said; here they are found in the
// sheet. Pure functions: tested with node.

import { INFO_STEP, pageOf } from "../lab-logic.js";
import { isNumericType, sampleRuns } from "../overview-logic.js";
import { headersOf, matchColumn, numberOf, plain, unnumbered } from "./columns-logic.js";

const MAX_GROUPS = 4; // different values said in one line
const NOT_FILLED = "not filled";

const squeezed = (text) => String(text).toLowerCase().replace(/\s+/g, "");
const listed = (items) => (items.length > 1 ? items.slice(0, -1).join(", ") + " and " + items[items.length - 1] : items[0]);

// ---- a value as said, and the sheet's

// units as they are said, by what they measure; times in seconds
const UNITS = [
  [["s", "sec", "secs", "second", "seconds"], "time", 1],
  [["min", "mins", "minute", "minutes"], "time", 60],
  [["h", "hr", "hour", "hours"], "time", 3600],
  [["°c", "c", "degree", "degrees", "degreecelsius", "degreescelsius", "celsius"], "°c", 1],
  [["rpm", "rotationsperminute"], "rpm", 1],
  [["nm", "nanometer", "nanometers", "nanometre", "nanometres"], "nm", 1],
  [["mm", "millimeter", "millimeters", "millimetre", "millimetres"], "mm", 1],
  [["ul", "µl", "μl", "microliter", "microliters", "microlitre", "microlitres"], "ul", 1],
  [["ml", "milliliter", "milliliters", "millilitre", "millilitres"], "ml", 1],
  [["%", "percent"], "%", 1],
  [["mbar", "millibar"], "mbar", 1],
  [["bar"], "bar", 1],
];
const unitOf = (text) => UNITS.find(([names]) => names.includes(squeezed(text).replace(/\./g, "")));

// A number as the sheet writes it and as it is said: "100.0", "1e-05"
// (the sheet's small and large values), "-.5".
const NUMBER = String.raw`-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?`;
const WHOLE = new RegExp("^" + NUMBER + "$");
const HEAD = new RegExp("^" + NUMBER);
const asNumber = (text) => (WHOLE.test(text) ? Number(text) : null);
// equal as measured, at any size: 1e-5 is 0.00001, and is not 2e-5
const sameNumber = (a, b) => Math.abs(a - b) <= 1e-9 * Math.max(Math.abs(a), Math.abs(b));

// "120 degrees" is 120 in a column of °C, "1 minute" is 60 in a column
// of seconds and is not 1. A unit that cannot be brought to the column's
// is no match; a bare number is the column's unit.
function sameQuantity(said, number, unit) {
  const head = said.match(HEAD);
  if (!head) return false;
  const saidUnit = said.slice(head[0].length);
  if (!saidUnit || !unit) return sameNumber(Number(head[0]), number);
  const [from, to] = [unitOf(saidUnit), unitOf(unit)];
  if (!from || !to || from[1] !== to[1]) return saidUnit === squeezed(unit) && sameNumber(Number(head[0]), number);
  return sameNumber((Number(head[0]) * from[2]) / to[2], number);
}

// How a said value is a cell's: "exact", "close" (text only: the
// shorter the start of the longer, "20 minutes" is "20min", "acetone"
// is "ACE"), or null. A numeric column's values are numbers, and never
// close: "1" is not "10". A text column's "001" is a code, not a 1.
function matchOf(said, value, cell) {
  const [a, b] = [squeezed(said), squeezed(value)];
  if (isNumericType(cell.type)) {
    const number = asNumber(b);
    if (number !== null) return sameQuantity(a, number, cell.unit) ? "exact" : null;
    return a === b ? "exact" : null;
  }
  if (a === b) return "exact";
  return a.length > 1 && b.length > 1 && (a.startsWith(b) || b.startsWith(a)) ? "close" : null;
}

// The values of a column that are the one said → {values, exact}: the
// exact ones when there are any ("C60" is not "C60+BCP" then), else the
// close ones.
function valuesSaid(cell, said) {
  const hits = cell.values.filter((v) => v.value !== null).map((v) => ({ v, how: matchOf(said, v.value, cell) }));
  const exact = hits.filter((h) => h.how === "exact");
  return { values: (exact.length ? exact : hits.filter((h) => h.how)).map((h) => h.v), exact: exact.length > 0 };
}

const inRow = (v, row) => !v.rows || v.rows.includes(row);
const holdsAt = (cell, said, row) => valuesSaid(cell, said).values.some((v) => inRow(v, row));

// a column's value in one sheet row: "100 °C", "not filled"
function valueAt(cell, row) {
  const values = (cell?.values ?? []).filter((v) => v.value !== null && inRow(v, row));
  if (!values.length) return NOT_FILLED;
  return [...new Set(values.map((v) => v.value))].join(" / ") + (cell.unit ? " " + cell.unit : "");
}

// ---- which samples

// "sample 4", "samples 4–8", "samples 1–3, 7 and 9", in the names and
// runs the overview writes (sampleRuns)
function samplesText(samples) {
  const names = [...new Set(samples.map((s) => s.name))];
  return (names.length > 1 ? "samples " : "sample ") + listed(sampleRuns(names));
}

// a sample as it was named and a sheet label: "4" is "04", "a1" is "A1"
function sameLabel(label, named) {
  if (label === null) return false;
  const [a, b] = [squeezed(label), squeezed(named)];
  return a === b || (/^\d+$/.test(a) && /^\d+$/.test(b) && Number(a) === Number(b));
}

// the column a group of samples is named by: of the step given, else of
// the Experiment Info, else of the first step that has it
function groupCell(where, pages) {
  const order = [pageOf(where.step, pages), pageOf(INFO_STEP, pages), ...pages].filter(Boolean);
  for (const page of order) {
    const column = matchColumn(where.column, Object.keys(page.cells ?? {}));
    if (column) return page.cells[column];
  }
  return null;
}

// The samples the reader named ({numbers, ranges, first, last, all,
// where}) → {samples, none: what was asked and is not in the sheet}.
// A group and numbers together are the samples in both ("of the first
// ten, the 20min ones").
function pick(chosen, pages) {
  const all = pages[0].samples;
  const none = [];
  let named = null;
  const add = (list) => {
    named = named ?? new Set();
    for (const sample of list) named.add(sample);
  };
  for (const n of chosen.numbers ?? []) {
    const hit = all.filter((s) => sameLabel(s.label, n));
    if (hit.length) add(hit);
    else none.push("no sample " + n);
  }
  for (const [from, to] of chosen.ranges ?? []) {
    const hit = all.filter((s) => /^\d+$/.test(s.label ?? "") && Number(s.label) >= from && Number(s.label) <= to);
    if (hit.length) add(hit);
    else none.push("no samples " + from + "–" + to);
  }
  if (chosen.first) add(all.slice(0, chosen.first));
  if (chosen.last) add(all.slice(-chosen.last));
  let group = null;
  if (chosen.where) {
    const cell = groupCell(chosen.where, pages);
    // the subbatch is no column of the pages: the samples carry it
    const ofSubbatch = !cell && /^sub ?batch$/.test(plain(chosen.where.column));
    group = all.filter((s) => (ofSubbatch ? sameLabel(s.subbatch, chosen.where.value) : cell && holdsAt(cell, chosen.where.value, s.row)));
    if (!group.length) none.push("no sample with " + plain(chosen.where.column) + " " + chosen.where.value);
  }
  const picked = named && group ? group.filter((s) => named.has(s)) : (group ?? (named ? all.filter((s) => named.has(s)) : chosen.all ? all : []));
  return { samples: picked, none };
}

// ---- a column pointed at by the value next to it

// "The volume of the acetone": the columns of the step that hold the
// value (Solvent 1 name), each with the asked column of its number
// (Solvent 1 volume) → [{holder, column}]. [] when the value is there
// and no column of its number is the one asked; null when no column
// holds it.
export function anchored(asked, anchor, page) {
  const cells = page.cells ?? {};
  const said = Object.keys(cells).map((header) => ({ header, ...valuesSaid(cells[header], anchor.value) }));
  let holders = said.filter((s) => s.values.length);
  if (!holders.length) return null;
  if (holders.some((h) => h.exact)) holders = holders.filter((h) => h.exact);
  // the column the reader named for the value, when it is among them
  const named = unnumbered(anchor.column ?? "");
  const those = holders.filter((h) => named && (unnumbered(h.header).includes(named) || named.includes(unnumbered(h.header))));
  if (those.length) holders = those;
  const pairs = [];
  for (const { header } of holders) {
    const group = headersOf(page).filter((h) => h !== header && numberOf(h) === numberOf(header));
    const names = group.map(unnumbered);
    const hit = matchColumn(unnumbered(asked), names) ?? byAWord(unnumbered(asked), names);
    if (hit) pairs.push({ holder: header, column: group[names.indexOf(hit)] });
  }
  return pairs;
}

// When the spelling match failed: the one column next to the value
// sharing a word with the asked text ("solution volume" for "solvent
// volume"). Not for the plain column match: there the whole sheet is in
// play.
const WORDS_NOT_MEANT = new Set(["the", "of", "a", "an", "in", "at", "for"]);
function byAWord(asked, names) {
  const said = new Set(asked.split(" ").filter((word) => word && !WORDS_NOT_MEANT.has(word)));
  if (!said.size) return null;
  const sharing = names.filter((name) => name.split(" ").some((word) => said.has(word)));
  return sharing.length === 1 ? sharing[0] : null;
}

// the asked column's value in one row: of the columns next to those that
// hold the value in that row; null when none does
function pointedAt(via, cells, row) {
  const here = via.pairs.filter((p) => holdsAt(cells[p.holder], via.value, row));
  if (!here.length) return null;
  return [...new Set(here.map((p) => valueAt(cells[p.column], row)))].join(" / ");
}

// ---- the answers

// "samples 1–3: 100 °C; samples 4–6: 120 °C": the samples by their value
function byValue(samples, valueOf) {
  const groups = new Map();
  for (const sample of samples) {
    const value = valueOf(sample.row);
    groups.set(value, [...(groups.get(value) ?? []), sample]);
  }
  const parts = [...groups].map(([value, group]) => samplesText(group) + ": " + value);
  const more = parts.length - MAX_GROUPS;
  return more > 0 ? [...parts.slice(0, MAX_GROUPS), "and " + more + " more values"] : parts;
}

const sentence = (head, parts) => head + ": " + parts.join("; ") + ".";

// A request about some samples, or with a column pointed at by a value
// → the answer's text. null: not such a request, or the pages do not
// hold the sheet by row; the caller answers for the column as a whole.
// whole(column): that answer's text.
export function rowAnswer(request, page, pages, name, whole) {
  const all = pages[0]?.samples ?? [];
  const cells = page.cells ?? {};
  const { via } = request;
  if (request.query === "which") return all.length ? which(request, cells, all, name) : null;
  if (via && (!request.samples || !all.length)) {
    // The value is in every sample's row, in one column each: the
    // columns as a whole. Else only the rows that hold it are answered,
    // never the columns' other values.
    const everywhere = via.pairs.every((p) => all.every((s) => holdsAt(cells[p.holder], via.value, s.row)));
    if (everywhere) return [...new Set(via.pairs.map((p) => p.column))].map((column, i) => (i ? whole(column).slice(name.length + 2) : whole(column))).join(" ");
  }
  if (!all.length || (!via && !request.samples)) return null;
  const { samples, none } = request.samples ? pick(request.samples, pages) : { samples: all.filter((s) => pointedAt(via, cells, s.row) !== null), none: [] };
  if (!samples.length) return sentence(name, none.length ? none : ["no such samples"]);
  const who = samplesText(samples);
  if (request.query === "column") {
    const valueOf = via ? (row) => pointedAt(via, cells, row) ?? "no " + via.value : (row) => valueAt(cells[request.column], row);
    const columns = via ? [...new Set(via.pairs.map((p) => p.column))] : [request.column];
    // pointed at by a value, the column may differ by sample
    const asked = columns.length > 1 ? unnumbered(request.asked) + " of the " + via.value : plain(columns[0]);
    return sentence(name + ", " + asked, [...byValue(samples, valueOf), ...none]);
  }
  if (request.query === "empty") {
    const empty = (column) => samples.some((s) => valueAt(cells[column], s.row) === NOT_FILLED);
    const open = [...Object.keys(cells).filter(empty), ...page.unfilled].map(plain);
    return sentence(name + ", " + who, [open.length ? open.length + " not filled: " + open.join(", ") : "everything is filled", ...none]);
  }
  // what the step holds for them
  const values = (column) => [...new Set(samples.map((s) => valueAt(cells[column], s.row)))].filter((v) => v !== NOT_FILLED);
  const filled = Object.keys(cells)
    .filter((column) => values(column).length)
    .map((column) => plain(column) + " " + values(column).join(" / "));
  return sentence(name + ", " + who, [...(filled.length ? filled : ["nothing is filled"]), ...none]);
}

// which samples have the value in the column (null: have it empty)
function which(request, cells, all, name) {
  const cell = cells[request.column];
  const head = name + ", " + plain(request.column) + (request.value === null ? " " + NOT_FILLED : " " + request.value);
  // a column nobody filled has no cell: empty for all, a value for none
  const has = (row) => (request.value === null ? valueAt(cell, row) === NOT_FILLED : Boolean(cell) && holdsAt(cell, request.value, row));
  const hit = all.filter((s) => has(s.row));
  if (!hit.length) return head + ": no sample.";
  if (hit.length === all.length) return head + ": all " + hit.length + " samples.";
  return head + ": " + samplesText(hit) + (hit.length > 1 ? " (" + hit.length + ")" : "") + ".";
}
