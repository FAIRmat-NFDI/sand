// The lab view's content from the sheet view: one page per step, and
// the Experiment Info page before them (position 0: the sheet's header,
// not a step). A page names every column of its step as the sheet does,
// the empty ones too: the user says these names.
// Pure functions: tested with node.

import { missingText } from "./edit-logic.js";
import { labelsOf, rowNames, valueCell } from "./overview-logic.js";

const SOME_EMPTY = " · some empty"; // as valueCell ends a partly filled column

const SHOWN_TEXTS = 3; // more different texts than this are counted, not listed
const INFO = "Experiment Info";

// "120 / 115", "900–2700 rpm" as the overview writes them; many
// different texts ("14 different values") would fill the panel
function valueOf(column) {
  const texts = column.values.filter((v) => v.value !== null);
  const cell = valueCell(column);
  if (texts.length > SHOWN_TEXTS && cell.includes(" / ")) {
    return texts.length + " different values" + (cell.endsWith(SOME_EMPTY) ? SOME_EMPTY : "");
  }
  return cell;
}

// partly: filled for some samples only (the value says so too)
function row(column) {
  const value = valueOf(column);
  return { name: column.name, value, partly: value.endsWith(SOME_EMPTY) };
}

// A column's values with the sheet rows each is in, its unit and type: for a
// question about some samples ("sample 4's temperature"). No rows: the
// value of every sample.
function cells(columns) {
  return Object.fromEntries(columns.map((c) => [c.name, { unit: c.unit ?? null, type: c.type ?? null, values: c.values.map((v) => ({ value: v.value, rows: v.rows ?? null })) }]));
}

// the column ids count up in sheet order
function inSheetOrder(columns) {
  return [...columns].sort((a, b) => a.column_id.localeCompare(b.column_id));
}

function infoPage(view) {
  const info = view.info || {};
  const steps = new Set((view.steps || []).map((s) => s.label));
  const fields = (info.fields || []).map((f) => ({ ...f, values: [{ value: f.value }] }));
  // an Experiment Info column that varies is no field
  const varying = (view.variations || []).filter((v) => !steps.has(v.step));
  const samples = info.samples ?? 0;
  const columns = inSheetOrder([...fields, ...varying]);
  const names = rowNames(info.rows || []);
  return {
    // each sample's label, its name as the overview writes it ("1 of
    // subbatch 0" when the labels repeat, "row 7" without a label), its
    // subbatch and its sheet row
    samples: (info.rows || []).map((r) => ({ label: r.label === null ? null : String(r.label), name: String(labelsOf([r.row], names)[0]), subbatch: r.subbatch ?? null, row: r.row })),
    cells: cells(columns),
    position: 0,
    label: INFO,
    title: INFO,
    sub: [samples + (samples === 1 ? " sample" : " samples")],
    rows: columns.map(row),
    unfilled: (info.unfilled || []).map((c) => c.header),
  };
}

function stepPage(step) {
  return {
    position: step.position,
    label: step.label,
    // "2. Spin Coating": the number says which of the spin coatings
    title: step.step_type ? step.position + ". " + step.step_type : step.label,
    sub: [step.material, step.layer].filter(Boolean),
    rows: step.params.map(row),
    cells: cells(step.params),
    unfilled: (step.unfilled || []).map((c) => c.header),
  };
}

export function labPages(view) {
  return [infoPage(view), ...(view.steps || []).map(stepPage)];
}

// How a request names a page: a step by its number, the Experiment
// Info as "info". It is no step, so there is no step 0.
export const INFO_STEP = "info";
export const isStepRef = (step) => step === INFO_STEP || Number.isInteger(step);
export const stepOf = (page) => (page.position === 0 ? INFO_STEP : page.position);
export function pageOf(step, pages) {
  if (step === INFO_STEP) return pages.find((p) => p.position === 0);
  return Number.isInteger(step) && step > 0 ? pages.find((p) => p.position === step) : undefined;
}

// The page a step action asks for ({action: "step", step}, "next" or
// "previous", from the arrow buttons or the assistant): its index, or
// -1 when the sheet has none (a step that is not there, next at the
// last, previous at the first, an action not about steps). The
// Experiment Info (position 0) is no step: "previous" stops at step 1,
// its name and the strip lead to it.
export function pageAsked(request, pages, index) {
  if (request.action === "step") return pages.indexOf(pageOf(request.step, pages));
  if (request.action === "next") return index + 1 < pages.length ? index + 1 : -1;
  if (request.action === "previous") return index > 0 && pages[index - 1].position !== 0 ? index - 1 : -1;
  return -1;
}

const MAX_TERMS = 60; // the relay keeps fewer still (services/deepgram.py)
const MAX_TERM_LENGTH = 50;

// A word the transcriber needs help with: two words or more, or a name
// with a digit or a capital inside ("PbI2", "DMSO"), or a long one
// ("Evaporation"). Everyday words ("Date", "Notes", "Glass") only cost
// budget, and a number in a name ("Time 1", "Solvent 1 name") is said
// as the bare name.
function worthTelling(term) {
  if (/\s/.test(term)) return true;
  if (/\d|^.+[A-Z]/.test(term)) return true;
  return term.length >= 8;
}

const MAX_PER_COLUMN = 6; // a column of sample names must not use up the budget

// a column's name without its unit, then its values one by one
function columnWords(column) {
  const values = column.values ? column.values.map((v) => v.value) : [column.value];
  return [column.name, ...values.filter(Boolean).slice(0, MAX_PER_COLUMN)];
}

// Every column name of the sheet, without its unit: what tells the 2 of
// "solvent 2 volume" from a value (value-marks-logic.js).
export function sheetHeaders(view) {
  const info = view.info || {};
  const columns = [...(info.fields || []), ...(info.unfilled || []), ...(view.variations || [])];
  for (const step of view.steps || []) columns.push(...step.params, ...(step.unfilled || []));
  return [...new Set(columns.map((column) => column.name).filter(Boolean))];
}

// The sheet's words the transcriber is told to listen for: step types,
// column names without their units, materials and other text values.
// From the sheet view, not the pages: a page shows a varying column as
// "A / B / C" or "4 different values", the words are in the view.
// Numbers and short everyday words are left out ("3000", "Notes").
export function sheetTerms(view) {
  const info = view.info || {};
  const steps = view.steps || [];
  const stepLabels = new Set(steps.map((s) => s.label));
  const raw = [...(info.fields || []), ...(info.unfilled || [])].flatMap(columnWords);
  // an Experiment Info column that varies is no field
  raw.push(...(view.variations || []).filter((v) => !stepLabels.has(v.step)).flatMap(columnWords));
  for (const step of steps) {
    raw.push((step.step_type || step.label).replace(/^\d+[.:]\s*/, ""), step.material, step.layer);
    raw.push(...[...step.params, ...(step.unfilled || [])].flatMap(columnWords));
  }
  const seen = new Set();
  const terms = [];
  for (const text of raw.filter(Boolean)) {
    const term = text.trim().replace(/\s+\d+(?=\s|$)/g, "");
    if (!/^\p{L}/u.test(term) || term.length < 3 || term.length > MAX_TERM_LENGTH) continue;
    if (!worthTelling(term) || seen.has(term.toLowerCase())) continue;
    seen.add(term.toLowerCase());
    terms.push(term);
    if (terms.length === MAX_TERMS) break;
  }
  return terms;
}

const ONE_COLUMN = 9; // more rows than this go in two columns

// How a page's rows are laid out so that all are in view: in sheet
// order down one column, or down two.
export function rowLayout(count) {
  const cols = count > ONE_COLUMN ? 2 : 1;
  return { cols, per: Math.max(1, Math.ceil(count / cols)) };
}

// The notes so far as the lab view lists them, the newest first: what
// was said, or where a recording's transcription stands.
export function labNotes(items) {
  return [...items]
    .sort((a, b) => (Date.parse(b.datetime) || 0) - (Date.parse(a.datetime) || 0))
    .map((item) => ({
      id: item.entry_id,
      datetime: item.datetime || null,
      text: item.text || missingText(item),
      pending: !item.text,
      corrected: Boolean(item.corrected), // its text was changed by hand in the full view
    }));
}

// The notes recorded while this step was shown: by their label (see
// labStepLabel), whatever step they speak of. A note made in the full
// view has no step and is in no step's history.
export function notesOfStep(items, label) {
  return items.filter((item) => (item.label || "") === label);
}

// the notes that got their text since the load before; known: the ids
// that had one then
export function gotText(items, known) {
  return items.filter((item) => item.text && !known.has(item.entry_id));
}

// The strip above the step: the Experiment Info, then every step by
// number and short name, the shown one marked. The user reads the
// number to say ("step 3"); the Experiment Info is no step and has none.
export function stepStrip(pages, index) {
  return pages.map((page, i) => ({
    position: page.position,
    number: page.position === 0 ? "" : String(page.position),
    name: page.position === 0 ? "Info" : page.title.replace(/^\d+[.:]\s*/, ""),
    current: i === index,
  }));
}

// the page to show after a refresh of the sheet: the same step, or the
// first when the sheet no longer has it
export function pageIndex(pages, position) {
  const index = pages.findIndex((p) => p.position === position);
  return index < 0 ? 0 : index;
}

// Under the timer while recording. The label is the step shown at the
// start; the words still decide which step is edited.
export function recordingStepText(stepLabel) {
  return stepLabel
    ? 'Step label: "' + stepLabel + '". Naming another step in your words updates that step.'
    : "No step label: say the step in your words.";
}
