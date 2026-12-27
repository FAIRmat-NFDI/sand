// The sheet overview's content from the sheet view: one card per step
// with its filled parameters folded into readable rows, the samples
// grouped by what varies, and the summary line. Pure functions: tested
// with node. Nothing is invented: every value is the sheet's, the only
// vocabulary added is the label of a column family without a name
// column ("Spin" for a rotation step).

import { fieldKey, lower } from "./sheet-header-logic.js";

// columns that make a step's headline rather than a row
const HEADLINE = { material_name: "material", layer_type: "layer", tool_gb_name: "tool" };
// a family's label when no text column of it names the thing
const FAMILY_LABELS = { rotation_steps: "Spin", cleaning_steps: "Cleaning", solvents: "Solvent", solutes: "Solute" };
const RANGE_FROM = 4; // this many distinct numbers read better as "900–2700"
const NUMERIC = new Set(["int", "float"]); // a text column's "001" is a code, not a number
export const isNumericType = (type) => NUMERIC.has(type);
export const EMPTY = "(empty)";

function isNumber(text) {
  return /^-?\d+(\.\d+)?$/.test(text);
}

function withUnit(text, unit) {
  return unit && text ? text + " " + unit : text;
}

// a parameter's value cell: one value, "120 / 115", "900–2700" for many
// numbers of a numeric column, with the unit once; "· some empty" when
// cells are empty
export function valueCell(param) {
  const texts = param.values.filter((v) => v.value !== null).map((v) => v.value);
  const empties = param.values.some((v) => v.value === null);
  let text = "";
  if (texts.length === 1) {
    text = texts[0];
  } else if (texts.length >= RANGE_FROM && NUMERIC.has(param.type) && texts.every(isNumber)) {
    const numbers = texts.map(Number);
    text = Math.min(...numbers) + "–" + Math.max(...numbers);
  } else if (texts.length) {
    text = texts.join(" / ");
  }
  text = withUnit(text, param.unit);
  if (empties && texts.length) text += " · some empty";
  return text;
}

// what a column held before the confirmed edits, shown struck out before
// the value: "3000", a few old values as "100 / 110", more as "various"
const SHOWN_OLDS = 3;

function changeNote(columnId, changed) {
  const cells = changed.filter((c) => c.column_id === columnId);
  if (!cells.length) return "";
  // an empty old cell is still a change: "(empty)", as the server writes None
  const olds = [...new Set(cells.map((c) => c.old || "(empty)"))];
  return olds.length > SHOWN_OLDS ? "various" : olds.join(" / ");
}

function familyLabel(family, families) {
  const base = FAMILY_LABELS[family.group];
  const siblings = [...families.keys()].filter((k) => k.startsWith(family.group + ":")).length;
  return siblings > 1 ? base + " " + family.index : base;
}

// The blocks a card writes the way a recipe does: the solution (its
// solvents, solutes and loose "Solution …" columns) and the spin program
// (its rotation steps and loose "Spin …" columns) each stand behind one
// label. A block forms when the step has the block's core family: a
// cleaning step's solvent is no solution, a lone spin delay no program.
const BLOCKS = [
  { label: "solution", core: "solutes", groups: new Set(["solvents", "solutes"]) },
  { label: "spin", core: "rotation_steps", groups: new Set(["rotation_steps"]), steps: true },
];
function blocksOf(params) {
  return BLOCKS.filter((b) => params.some((p) => p.family?.group === b.core));
}
function blockOf(param, blocks) {
  return blocks.find((b) => (param.family && b.groups.has(param.family.group))
    || new RegExp("(^|_)" + b.label + "(_|$)").test(fieldKey(param.name))) || null;
}

// a loose column inside a block: the block says its word, the column's
// other words say what the number is ("volume 80 uL", "T 70 °C", "delay 5 s")
// or what is so ("filtered", "no filtered")
function blockValue(p, block, changed) {
  const value = valueOf(p, changed, { drop: new Set(wordsOf(p).map((w) => w.toLowerCase())) });
  if (p.type === "text") {
    value.text = value.text.replace(new RegExp("(^|\\s)" + block.label + "(?=\\s|$)", "i"), "").trim();
    return value;
  }
  const words = wordsOf(p).filter((w) => w.toLowerCase() !== block.label).map((w) => shortName(lower(w)));
  if (words.length) Object.assign(value, { text: words.join(" ") + " " + value.text, lead: words.join(" ") });
  return value;
}

// the column that names a family's thing: "Solvent 1 name", "Material
// name 2", "Source material name 1", or a cleaning step's bare "Solvent 1"
function isNameColumn(param) {
  const key = fieldKey(param.name);
  return param.type === "text" && (/_name(_\d+)?$/.test(key) || /^solvent_\d+$/.test(key));
}

function isNote(param) {
  return /(^|_)(notes?|comments?|remarks?)($|_)/.test(fieldKey(param.name));
}

// a note on some samples is not a process parameter that varies
function variesOf(param) {
  return param.values.length > 1 && !isNote(param);
}

function stepVaries(step) {
  return step.params ? step.params.some(variesOf) : Boolean(step.varies);
}

// How the lab writes a value. The unit says what a number is ("3 mbar",
// "250 nm"), so the column's measure word goes; the other words stay as
// a short qualifier only where needed: for a time or a temperature
// standing alone ("source 120 °C"), or when the card has the unit twice
// ("rotation 1 min · rest 10 min"). A category column's value speaks for
// itself ("milled", "N2"); a yes/no column is its words, or "no" and them.
// A temperature is "T" ("substrate T"); a few columns have the short
// name the lab uses ("RH").
const MEASURE_WORDS = new Set(["time", "temperature", "duration", "speed", "rate", "distance", "pressure",
  "volume", "thickness", "ratio", "concentration", "area", "power", "voltage", "current", "flow",
  "frequency", "acceleration", "amount", "mass", "weight", "length", "width", "height", "size"]);
const CATEGORY_WORDS = new Set(["state", "type", "mode", "atmosphere", "athmosphere", "method", "gas"]);
const TIME_LIKE = new Set(["time", "temperature", "duration"]);
const SHORT = { relative_humidity: "RH" };
const FLAGS = { yes: true, no: false, true: true, false: false };

// a column's words without trailing numbers: "Substrate temperature 2"
function wordsOf(param) {
  return String(param.name).trim().split(/\s+/).filter((w) => !/^\d+$/.test(w));
}

// the lab's word for a temperature, wherever one is named
function shortName(name) {
  return String(name).replace(/\btemperature\b/gi, "T");
}

function qualifier(param, drop) {
  const short = SHORT[fieldKey(param.name)];
  if (short) return short;
  return wordsOf(param)
    .filter((w) => !drop.has(w.toLowerCase()) && !CATEGORY_WORDS.has(w.toLowerCase()))
    .filter((w) => w.toLowerCase() === "temperature" || !MEASURE_WORDS.has(w.toLowerCase()))
    .map((w) => shortName(lower(w))).join(" ");
}

function isTimeLike(param) {
  return wordsOf(param).some((w) => TIME_LIKE.has(w.toLowerCase()));
}

function isCategory(param) {
  return wordsOf(param).some((w) => CATEGORY_WORDS.has(w.toLowerCase()));
}

// a parameter as one value of a line; `drop` are the words the line's
// label already says, `alone` is a value with no label before it
function valueOf(p, changed, { drop = new Set(), alone = false, unitCount = new Map() } = {}) {
  const value = { text: valueCell(p), varies: variesOf(p), changed: changeNote(p.column_id, changed) };
  const one = p.values.length === 1 ? String(p.values[0].value ?? "").trim().toLowerCase() : null;
  if (p.type === "text" && one !== null && one in FLAGS) {
    const words = wordsOf(p).map(lower).join(" ");
    value.text = FLAGS[one] ? words : "no " + words;
    return value;
  }
  let needed;
  if (SHORT[fieldKey(p.name)]) needed = true; // "RH 30 %"
  else if (p.type === "text") needed = !isCategory(p) && !isNameColumn(p) && !isNote(p);
  else if (!p.unit) needed = true; // a bare number says nothing by itself
  else needed = (alone && isTimeLike(p)) || (unitCount.get(p.unit) || 0) > 1;
  const words = needed ? qualifier(p, drop) : "";
  if (words) Object.assign(value, { text: words + " " + value.text, lead: words });
  return value;
}

function firstWord(name) {
  return String(name).trim().split(/\s+/)[0];
}

// a numbered family of a name and one bare ratio: "MAI" and 3
function ratioOf(name, rest) {
  return name && rest.length === 1 && !rest[0].unit && rest[0].values.length === 1
    && /ratio/.test(fieldKey(rest[0].name)) ? { name, ratio: rest[0] } : null;
}

// One step card: the step type as headline, the material with its
// layer and tool under it, and lines written the way the lab notes a
// step, in the sheet's order. A column family is one line behind its
// name ("Ethanol  80 uL", "PbI2  250 nm · 1 angstrom/s"); columns that
// share their first word are one line behind it ("annealing  10 min ·
// 100 °C · N2"); ratios read "MAI:MABr 3:1"; what is left runs together
// ("3 mbar · source 120 °C · milled"); a note stands alone at the end.
// Each value keeps its column: a varying one is a chip, a changed one
// carries its old value; the material, layer and tool of the headline
// too (`material` and `sub` are {text, changed}).
export function stepCard(step, changed = []) {
  const head = {};
  const families = new Map(); // "group:index" or column id -> params, in sheet order
  const order = new Map(step.params.map((p, i) => [p, i]));
  const unitCount = new Map();
  for (const p of step.params) {
    const role = HEADLINE[fieldKey(p.name)];
    if (role && p.values.length === 1 && !head[role]) {
      head[role] = { text: p.values[0].value, changed: changeNote(p.column_id, changed) };
      continue;
    }
    if (p.unit) unitCount.set(p.unit, (unitCount.get(p.unit) || 0) + 1);
    const key = p.family ? (p.family.group || "") + ":" + p.family.index : p.column_id;
    if (!families.has(key)) families.set(key, []);
    families.get(key).push(p);
  }
  const stepWord = firstWord(step.step_type).toLowerCase();
  const items = []; // {at, line} or {at, single: param}; singles run together
  const ratios = [];
  const text = (p) => String(p.values[0].value);
  const blocks = blocksOf(step.params);
  const inBlock = (p) => blockOf(p, blocks);
  for (const params of families.values()) {
    const family = params[0].family;
    const label = family && FAMILY_LABELS[family.group];
    const names = params.filter((p) => isNameColumn(p) && p.values.length === 1);
    // numbered columns without a group share a key by number alone, so
    // two names there ("Material name 1", "Source material name 1") are
    // two things: nothing merges
    const name = names.length === 1 || (names.length && label) ? names[0] : null;
    const rest = params.filter((p) => p !== name);
    const at = order.get(params[0]);
    const ratio = !label && ratioOf(name, rest);
    if (ratio) {
      ratios.push({ at, ...ratio });
    } else if (name && rest.length) {
      // the name says what the measures are: "PbI2  572 mg/ml"
      const drop = new Set(wordsOf(name).map((w) => w.toLowerCase()));
      const values = rest.map((p) => valueOf(p, changed, { drop })).filter((v) => v.text);
      // the material's own line needs no label: the card names it already;
      // inside a block each line says what it is
      const block = inBlock(name);
      const label = !block && text(name) === head.material?.text ? "" : text(name);
      items.push({ at, line: withLabelChange({ label, values }, label && changeNote(name.column_id, changed)), block });
    } else if (name) {
      items.push({ at, single: name, value: valueOf(name, changed), block: inBlock(name) }); // "Ethanol"
    } else if (label && rest.length > 1) {
      const siblings = [...families.keys()].filter((k) => k.startsWith(family.group + ":")).length;
      // the family's label says it: "Spin 1  400 rpm · 15 s"; inside the
      // block the steps of a spin program count: "step 1  400 rpm · 15 s"
      const drop = new Set(rest.flatMap((p) => wordsOf(p).map((w) => w.toLowerCase())).filter((w) => w === label.toLowerCase() || rest.every((p) => wordsOf(p).map((x) => x.toLowerCase()).includes(w))));
      const values = rest.map((p) => valueOf(p, changed, { drop }));
      const block = inBlock(rest[0]);
      let name = "";
      if (siblings > 1) name = block?.steps ? "step " + family.index : familyLabel(family, families);
      items.push({ at, line: { label: name, values }, block });
    } else {
      for (const p of params) items.push({ at: order.get(p), single: p, block: inBlock(p) });
    }
  }
  if (ratios.length) {
    ratios.sort((x, y) => x.at - y.at);
    items.push({
      at: ratios[0].at,
      line: withLabelChange({
        label: ratios.map((r) => text(r.name)).join(":"),
        values: [{
          text: ratios.map((r) => text(r.ratio)).join(":"),
          varies: false,
          // the old ratio: the parts not edited as they are
          changed: ratios.some((r) => changeNote(r.ratio.column_id, changed))
            ? ratios.map((r) => changeNote(r.ratio.column_id, changed) || text(r.ratio)).join(":")
            : "",
        }],
      }, ratios.some((r) => changeNote(r.name.column_id, changed))
        ? ratios.map((r) => changeNote(r.name.column_id, changed) || text(r.name)).join(":")
        : ""),
    });
  }
  // singles that share their first word: one line behind the word, or
  // behind nothing when it is the step's own ("Annealing" in an annealing)
  const groups = new Map();
  const singles = items.filter((i) => i.single && !i.value);
  for (const item of singles) {
    if (isNote(item.single) || item.block) continue;
    const word = firstWord(item.single.name);
    const key = word.toLowerCase();
    if (!groups.has(key)) groups.set(key, { word, items: [] });
    groups.get(key).items.push(item);
  }
  const notes = [];
  for (const item of singles) {
    const p = item.single;
    if (isNote(p)) {
      notes.push({ label: "", note: true, values: [valueOf(p, changed)] });
      items.splice(items.indexOf(item), 1);
      continue;
    }
    if (item.block) {
      item.value = blockValue(p, item.block, changed);
      continue;
    }
    const group = groups.get(firstWord(p.name).toLowerCase());
    if (group.items.length === 1) {
      item.value = valueOf(p, changed, { alone: true, unitCount });
      continue;
    }
    if (group.items[0] !== item) {
      items.splice(items.indexOf(item), 1);
      continue;
    }
    const drop = new Set([group.word.toLowerCase()]);
    const line = {
      label: group.word.toLowerCase() === stepWord ? "" : lower(group.word),
      values: group.items.map((g) => valueOf(g.single, changed, { drop, unitCount })),
    };
    delete item.single;
    item.line = line;
  }
  items.sort((x, y) => x.at - y.at);
  // a block's lines stand together behind its label, where its first
  // column is: each family on its own line, the loose columns run together
  const rest = items.filter((i) => !i.block);
  for (const block of blocks) {
    const members = items.filter((i) => i.block === block)
      .map((i) => (i.single?.family ? { ...i, line: { label: "", values: [i.value] } } : i));
    if (members.length) rest.push({ at: members[0].at, line: { label: block.label, lines: runTogether(members) } });
  }
  rest.sort((x, y) => x.at - y.at);
  const lines = runTogether(rest);
  lines.push(...notes);
  return {
    position: step.position,
    headline: step.step_type,
    material: head.material || null,
    sub: [head.layer, head.tool].filter(Boolean),
    empty: step.empty,
    varies: stepVaries(step),
    lines,
  };
}

// a name that labels its line ("proponal  900 s") was edited: its old
// name, as `labelChanged`
function withLabelChange(line, old) {
  return old ? { ...line, labelChanged: old } : line;
}

// lines as they are; loose values run together, in the sheet's order
function runTogether(items) {
  const lines = [];
  let run = null;
  for (const item of items) {
    if (item.line) {
      lines.push(item.line);
      run = null;
    } else if (run) {
      run.values.push(item.value);
    } else {
      run = { label: "", values: [item.value] };
      lines.push(run);
    }
  }
  return lines;
}

// the chips' names by row: the label; with labels repeated across
// subbatches (each restarts at 1), "1 of subbatch 0" as Catalog.names
// says it; a row without a label is named by its row (labelsOf)
export function rowNames(rows) {
  const labels = rows.map((r) => r.label).filter((l) => l !== null);
  const repeated = new Set(labels).size !== labels.length;
  const name = (r) => (repeated && r.label !== null && r.subbatch !== null
    ? r.label + " of subbatch " + r.subbatch
    : r.label);
  return new Map(rows.map((r) => [r.row, name(r)]));
}

// the chips of some samples: consecutive numbers as one, "1–4", as
// Catalog.names writes them; a missing sample breaks a run. "07", "1.5"
// and "A" are kept as written. "1 of subbatch 0": runs within a subbatch
export function sampleRuns(labels) {
  const runs = [];
  for (const label of labels) {
    const at = numbered(label);
    const last = runs[runs.length - 1];
    if (at && last?.at && at.prefix === last.at.prefix && at.suffix === last.at.suffix
      && at.n === last.at.n + 1) {
      last.labels.push(label);
      last.at = at;
    } else {
      runs.push({ labels: [label], at, first: at });
    }
  }
  return runs.map((r) => (r.labels.length === 1 ? r.labels[0]
    : r.first.prefix + r.first.n + "–" + r.at.prefix + r.at.n + r.at.suffix));
}

function numbered(label) {
  const m = /^(.*?)(\d+)( of subbatch .+)?$/.exec(label);
  if (!m || m[2] !== String(Number(m[2])) || /[.-]$/.test(m[1])) return null;
  return { prefix: m[1], n: Number(m[2]), suffix: m[3] || "" };
}

export function labelsOf(rows, byRow) {
  return rows.map((r) => byRow.get(r) ?? "row " + r);
}

function intersect(a, b) {
  const set = new Set(b);
  return a.filter((r) => set.has(r));
}

function axis(variation) {
  return { name: shortName(variation.name), unit: variation.unit, step: variation.step };
}

function valueLabel(value, unit) {
  return value === null ? EMPTY : withUnit(value, unit);
}

// The samples grouped by what varies. One varying column: its values,
// each with its samples. Two or more: a cross of the column with the
// fewest values (rows) and the one with the most values that meets
// every row (columns), as the design groups deposition time by
// substrate temperature; the other varying columns are only named.
// Without a crossing pair, each varying column is its own block.
export function sampleGroups(view) {
  const byRow = rowNames(view.info?.rows || []);
  const vars = (view.variations || []).filter((v) => v.values.length > 1 && !isNote(v));
  if (!vars.length) return { kind: "none" };
  const block = (v) => ({
    ...axis(v),
    groups: v.values.map((g) => ({ value: valueLabel(g.value, v.unit), labels: labelsOf(g.rows, byRow) })),
  });
  if (vars.length === 1) return { kind: "flat", blocks: [block(vars[0])], also: [] };
  // fewest values first; among equals, a column with empty cells (a
  // note on some samples) after the fully filled ones
  const hasEmpty = (v) => v.values.some((g) => g.value === null);
  const sorted = [...vars].sort((x, y) =>
    x.values.length - y.values.length || Number(hasEmpty(x)) - Number(hasEmpty(y)));
  const crosses = (a, b) =>
    a.values.every((ag) => b.values.every((bg) => intersect(ag.rows, bg.rows).length > 0));
  for (const a of sorted) {
    const crossing = sorted.filter((b) => b !== a && b.values.length >= a.values.length && crosses(a, b));
    if (!crossing.length) continue;
    const b = crossing[crossing.length - 1]; // the most values among them
    const rows = a.values.map((ag) => ({
      value: valueLabel(ag.value, a.unit),
      cells: b.values.map((bg) => ({
        value: valueLabel(bg.value, b.unit),
        labels: labelsOf(intersect(bg.rows, ag.rows), byRow),
      })),
    }));
    const also = vars.filter((v) => v !== a && v !== b).map((v) => shortName(v.name));
    return { kind: "cross", a: axis(a), b: axis(b), columns: b.values.map((g) => valueLabel(g.value, b.unit)), rows, also };
  }
  return { kind: "flat", blocks: vars.map(block), also: [] };
}

// the process parameters that vary, short: "substrate T", "deposition
// time"; the Experiment Info columns (a sample's own words) are no
// process parameter
export function varyingNames(view) {
  const names = (view.variations || [])
    .filter((v) => v.step !== "Experiment Info" && variesOf(v))
    .map((v) => shortName(String(v.name).split(" ").map(lower).join(" ")));
  // the same column in two steps is said once
  return [...new Set(names)];
}

// The layer stack, the way the lab names a batch: the substrate's
// conductive layer, then each step's material in order ("ITO / NiOx /
// PbI2 / C60 / Cu"). A varying material lists its values; a step without
// one (cleaning, an empty step) adds nothing. Empty cells (null from the
// server) are no name.
export function layerStack(view) {
  const layers = [];
  const conductive = (view.info?.fields || [])
    .find((f) => f.value !== "" && fieldKey(f.name || f.header) === "substrate_conductive_layer");
  if (conductive) layers.push(conductive.value);
  for (const step of view.steps || []) {
    const material = (step.params || []).find((p) => HEADLINE[fieldKey(p.name)] === "material");
    const names = (material?.values || []).map((v) => v.value).filter((v) => v !== null && v !== "");
    if (names.length) layers.push(names.join(" or "));
  }
  return layers.join(" / ");
}

// the one line the folded overview keeps: "9 steps · step 5 varies · 2 to check"
export function overviewSummary(view) {
  const steps = view.steps || [];
  const parts = [steps.length + (steps.length === 1 ? " step" : " steps")];
  const varying = steps.filter(stepVaries).map((s) => s.position);
  if (varying.length === 1) parts.push("step " + varying[0] + " varies");
  else if (varying.length) parts.push("steps " + varying.join(", ") + " vary");
  const warnings = (view.warnings || []).length;
  if (warnings) parts.push(warnings + " to check");
  const changed = new Set((view.changed || []).map((c) => c.column_id + ":" + c.row)).size;
  if (changed) parts.push(changed + (changed === 1 ? " cell edited" : " cells edited"));
  return parts.join(" · ");
}
