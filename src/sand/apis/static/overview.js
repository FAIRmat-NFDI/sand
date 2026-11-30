// The sheet overview between the header and the workspace: the steps as
// cards, the samples grouped by what varies, the warnings line. Foldable
// to its summary line; the fold is remembered in this browser, and until
// the user folds or unfolds it, the overview is open while the sheet has
// no updates and folded once it has.

import { overviewSummary, sampleGroups, sampleRuns, stepCard } from "./overview-logic.js";
import { metaLines } from "./sheet-header-logic.js";

const section = document.getElementById("sheet-overview");
const summaryEl = document.getElementById("overview-summary");
const toggleBtn = document.getElementById("overview-toggle");
const toggleIcon = document.getElementById("overview-toggle-icon");
const toggleLabel = document.getElementById("overview-toggle-label");
const body = document.getElementById("overview-body");
const warningsEl = document.getElementById("overview-warnings");
const substrateEl = document.getElementById("overview-substrate");
const stepsTitle = document.getElementById("steps-title");
const stepGrid = document.getElementById("step-grid");
const samplesBlock = document.getElementById("samples-block");
const samplesBox = document.getElementById("samples-box");
const OPEN_KEY = "sand.overview.open";
const LONG_VALUE = 24; // characters; a longer value may wrap inside

let chosen = null; // true/false once the user folded or unfolded, else null
let updates = null; // the shown sheet's update count, null while not known

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// a value the confirmed edits changed: "~~30~~ → 96 °C", inside the
// span, which may be a grid cell (a line's label)
function mark(span, old) {
  if (old) span.prepend(el("span", "value-old", old), el("span", "value-arrow", "→"));
  return span;
}

function setOpen(open) {
  body.hidden = !open;
  toggleBtn.setAttribute("aria-expanded", String(open));
  toggleIcon.textContent = open ? "expand_less" : "expand_more";
  toggleLabel.textContent = open ? "Hide" : "Show";
}

// the user's choice; else open without updates, folded with some. While
// the count is not known yet (the updates are loading) the fold stays as
// it is, so the overview does not open and then fold on every selection.
function applyFold() {
  if (chosen !== null) setOpen(chosen);
  else if (updates !== null) setOpen(!updates);
}

// the Sheet card tells how many updates the sheet has (null: not known)
export function setOverviewUpdates(count) {
  updates = count;
  if (chosen === null) applyFold();
}

function renderStep(card) {
  const article = el("article", "step-card");
  if (card.varies) article.classList.add("step-varies");
  if (card.empty) article.classList.add("step-empty");
  const top = el("div", "step-top");
  top.append(el("span", "step-number", String(card.position ?? "")));
  article.append(top);
  const title = el("div", "step-title");
  title.append(el("span", "step-headline", card.headline));
  if (card.material || card.sub.length) {
    const sub = el("span", "step-sub");
    if (card.material) sub.append(mark(el("span", "step-material", card.material.text), card.material.changed));
    card.sub.forEach((part, i) => {
      if (i || card.material) sub.append(el("span", "line-sep", "·"));
      sub.append(mark(el("span", "", part.text), part.changed));
    });
    title.append(sub);
  }
  article.append(title);
  if (card.empty) {
    article.append(el("p", "step-sub", "No data"));
    return article;
  }
  // two columns: the labels ("solution", "spin", "annealing") and what
  // they say; a block's lines stack in the second
  const lines = el("div", "step-lines");
  for (const line of card.lines) {
    lines.append(mark(el("span", "line-label", line.label), line.labelChanged));
    if (line.lines) {
      const inner = el("div", "step-block-lines");
      for (const sub of line.lines) inner.append(renderLine(sub, true));
      lines.append(inner);
    } else {
      lines.append(renderLine(line, false));
    }
  }
  article.append(lines);
  return article;
}

// inside a block the label is the line's own: the solvent's name, "step 1"
function renderLine(line, withLabel) {
  const p = el("p", line.note ? "step-line step-note" : "step-line");
  if (withLabel && line.label) p.append(mark(el("span", "line-name", line.label), line.labelChanged));
  line.values.forEach((value, i) => {
    if (i) p.append(el("span", "line-sep", "·"));
    // the words before the number stay first: "volume ~~80~~ → 100 uL"
    const lead = value.lead ? value.lead + " " : "";
    const span = el("span", "line-value", value.text.slice(lead.length));
    // the old value is inside the span too: "~~old~~ → new" counts whole
    if (value.text.length + (value.changed || "").length > LONG_VALUE) span.classList.add("long");
    if (value.varies) span.classList.add("value-varies");
    mark(span, value.changed).prepend(lead);
    p.append(span);
  });
  return p;
}

// the chips' colours: the sample groups of one row each get their own
const TONES = 6;

function chips(labels, tone) {
  const box = el("div", "sample-chips");
  for (const run of sampleRuns(labels)) box.append(el("span", "sample-chip tone-" + tone, run));
  return box;
}

function axisText(axis) {
  return axis.name + (axis.unit ? " [" + axis.unit + "]" : "");
}

function renderSamples(groups) {
  samplesBox.replaceChildren();
  samplesBlock.hidden = groups.kind === "none";
  if (groups.kind === "none") return;
  if (groups.kind === "flat") {
    groups.blocks.forEach((block) => {
      const row = el("div", "sample-row");
      const head = el("div", "sample-axis");
      head.append(el("span", "sample-axis-value", axisText(block)));
      head.append(el("span", "sample-axis-name", block.step));
      row.append(head);
      const cells = el("div", "sample-cells");
      cells.style.setProperty("--cells", String(block.groups.length));
      block.groups.forEach((group, j) => {
        const cell = el("div", "sample-cell");
        cell.append(el("span", "sample-cell-value", group.value));
        cell.append(chips(group.labels, j % TONES));
        cells.append(cell);
      });
      row.append(cells);
      samplesBox.append(row);
    });
    return;
  }
  // the row heads name the first axis; the second, across the cells,
  // needs its own head: its cells show bare values ("900 s")
  const across = el("div", "sample-row sample-across");
  across.append(el("div", "sample-axis"));
  const acrossName = el("div", "sample-across-name");
  acrossName.append(el("span", "sample-axis-name", axisText(groups.b)));
  acrossName.append(el("span", "sample-axis-step", groups.b.step));
  across.append(acrossName);
  samplesBox.append(across);
  groups.rows.forEach((row) => {
    const line = el("div", "sample-row");
    const head = el("div", "sample-axis");
    head.append(el("span", "sample-axis-value", row.value));
    head.append(el("span", "sample-axis-name", groups.a.name));
    head.append(el("span", "sample-axis-step", groups.a.step));
    line.append(head);
    const cells = el("div", "sample-cells");
    cells.style.setProperty("--cells", String(row.cells.length));
    row.cells.forEach((cell, j) => {
      const box = el("div", "sample-cell");
      box.append(el("span", "sample-cell-value", cell.value));
      box.append(chips(cell.labels, j % TONES));
      cells.append(box);
    });
    line.append(cells);
    samplesBox.append(line);
  });
  if (groups.also.length) {
    samplesBox.append(el("p", "sample-also", "Also varies: " + groups.also.join(", ")));
  }
}

// The overview of the shown sheet (the sheet view), or none.
export function showOverview(view) {
  section.hidden = !view;
  if (!view) return;
  summaryEl.textContent = overviewSummary(view);
  const warnings = view.warnings || [];
  warningsEl.replaceChildren();
  warningsEl.hidden = warnings.length === 0;
  if (warnings.length) {
    warningsEl.append(el("span", "material-icons", "error_outline"));
    warningsEl.append(el("span", "", warnings.join(" · ")));
  }
  const substrate = metaLines(view.info || {}).substrate;
  substrateEl.replaceChildren();
  substrateEl.hidden = substrate.length === 0;
  if (substrate.length) substrateEl.append(el("span", "line-label", "Substrate"), substrate.join(" · "));
  const steps = view.steps || [];
  stepsTitle.textContent = "Fabrication sequence · " + steps.length + (steps.length === 1 ? " step" : " steps");
  stepGrid.replaceChildren(...steps.map((step) => renderStep(stepCard(step, view.changed || []))));
  renderSamples(sampleGroups(view));
  applyFold();
}

export function initOverview() {
  try {
    const stored = localStorage.getItem(OPEN_KEY);
    if (stored === "true" || stored === "false") chosen = stored === "true";
  } catch { /* ignore */ }
  applyFold();
  toggleBtn.addEventListener("click", () => {
    chosen = body.hidden;
    setOpen(chosen);
    try { localStorage.setItem(OPEN_KEY, String(chosen)); } catch { /* ignore */ }
  });
}
