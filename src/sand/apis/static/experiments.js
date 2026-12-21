// The sheet header: "Drafts / <name>", the name a menu of the drafts
// made and "New draft from a batch"; ⋯ holds rename and the link to
// NOMAD. Under it the draft's three steps: the batch it started from, the
// edit (what tells it from other drafts, its layer stack), the send.
// With no draft open, the start panel lists drafts and batches instead.
// Other parts react to the selection through the handler set with
// onExperimentSelected. In code a draft is still an experiment
// (an InputCollection entry in NOMAD). A sent draft is done: it opens no
// more, only right after its send it stays shown, read-only.

import { errorDetail, experimentUrl } from "./api.js";
import { differenceRow, originCheckText } from "./batch-check-logic.js";
import { initBatches, loadBatches, stopBatches } from "./batches.js";
import { askCopy } from "./copy-dialog.js";
import { batchMatches, madeText, metaLines, projectOf, renameChoice, withRenamed } from "./sheet-header-logic.js";
import { layerStack } from "./overview-logic.js";
import { clearError, showError } from "./ui.js";

const header = document.getElementById("sheet-header");
const sheetNameEl = document.getElementById("sheet-name");
const switchEl = document.getElementById("sheet-switch");
const renameBtn = document.getElementById("rename-btn");
const moreBtn = document.getElementById("more-btn");
const moreMenu = document.getElementById("more-menu");
const renameInput = document.getElementById("sheet-name-edit");
const sheetLink = document.getElementById("sheet-link");
const stepOrigin = document.getElementById("step-origin");
const originLine = document.getElementById("origin-line");
const sheetOrigin = document.getElementById("sheet-origin");
const sheetOriginCheck = document.getElementById("sheet-origin-check");
const sheetOriginCheckText = document.getElementById("sheet-origin-check-text");
const checkToggle = document.getElementById("origin-check-toggle");
const checkTable = document.getElementById("origin-check-table");
const checkRows = document.getElementById("origin-check-rows");
const sheetMeta = document.getElementById("sheet-meta");
const sheetStack = document.getElementById("sheet-stack");
const sheetsBtn = document.getElementById("sheets-btn");
const newDraftBtn = document.getElementById("new-draft-btn");
const sheetsMenu = document.getElementById("sheets-menu");
const sheetsSearch = document.getElementById("sheets-search");
const sheetsList = document.getElementById("sheets-list");
const startPanel = document.getElementById("sheet-start");
const closeStartBtn = document.getElementById("close-start-btn");
const draftsSection = document.getElementById("start-drafts");
const draftList = document.getElementById("draft-list");
const sheetProblems = document.getElementById("sheet-problems");
const SELECTED_EXPERIMENT_KEY = "sand.selectedExperiment";

let experiments = []; // newest first, as listed
let experimentsById = {};
let selectedId = "";
let selectionHandler = () => {};
let locked = false; // a recording runs: no switching, no new draft
let uploading = false; // a new draft is being made
let renaming = false; // a rename request is on its way
let originFor = null; // entry id of the sheet whose origin is shown or loading
// the shown draft's batch, and which Excel its sheet view was built from
let batchOf = { entryId: null, shown: null };

export function selectedExperiment() {
  return experimentsById[selectedId] || null;
}

export function requireExperiment() {
  const experiment = selectedExperiment();
  if (!experiment) {
    showError("Open a draft first, or start one.");
    return null;
  }
  return experiment;
}

// called with the new selection (or null) whenever it changes
export function onExperimentSelected(handler) {
  selectionHandler = handler;
}

// a recording keeps its sheet: no switching until it is stopped
export function lockExperimentSelect(on) {
  locked = on;
  sheetsBtn.disabled = on;
  newDraftBtn.disabled = on;
  if (on) {
    closeMenu();
    closeMore();
    if (selectedId) showStart(false);
  }
}

// --- the header's texts ------------------------------------------------------

function renderParts(el, parts) {
  el.replaceChildren();
  parts.forEach((part, i) => {
    if (i) el.append(" · ");
    const span = document.createElement("span");
    span.textContent = part;
    el.append(span);
  });
  el.hidden = parts.length === 0;
}

// The header for the selected sheet: `view` is the sheet view (GET
// .../sheet-view), null for an experiment made without a sheet,
// undefined while it is not known (loading, or the read failed): then
// the header claims nothing about the sheet.
export function showSheet(experiment, view) {
  header.classList.toggle("no-sheet", !experiment);
  header.classList.toggle("sheet-missing", view === null);
  batchOf = {
    entryId: experiment?.entry_id ?? null,
    shown: view ? { batch: view.info?.batch ?? null, sha256: view.sha256, source: view.source } : null,
  };
  if (!experiment) {
    sheetNameEl.textContent = "";
    sheetLink.hidden = true;
    hideOrigin();
    originFor = null;
    renderParts(sheetMeta, []);
    renderParts(sheetStack, []);
    return;
  }
  // callers hold the object they were given; a rename replaced it in the list
  const listed = experimentsById[experiment.entry_id] || experiment;
  sheetNameEl.textContent = listed.name || listed.upload_id;
  sheetLink.href = experiment.entry_url;
  sheetLink.hidden = false;
  // with the sheet's view: a new sheet's files have landed in NOMAD
  if (view && experiment.entry_id !== originFor) loadOrigin(experiment);
  else if (!view && experiment.entry_id !== originFor) hideOrigin();
  if (!view) {
    renderParts(sheetMeta, view === null ? ["Made without an Excel: nothing to update here."] : []);
    renderParts(sheetStack, []);
    return;
  }
  renderParts(sheetMeta, metaLines(view.info || {}).main);
  const stack = layerStack(view);
  renderParts(sheetStack, stack ? [stack] : []);
}

// the batch in NOMAD the sheet was copied from, once per sheet shown
async function loadOrigin(experiment) {
  originFor = experiment.entry_id;
  hideOrigin();
  try {
    const res = await fetch(experimentUrl(experiment, "origin"));
    const origin = res.ok ? await res.json() : null;
    if (originFor !== experiment.entry_id || !origin) return;
    const project = projectOf(origin);
    sheetOrigin.textContent = project ? project + " / " + origin.name : origin.name;
    sheetOrigin.href = origin.upload_url;
    originLine.hidden = false;
    stepOrigin.classList.add("is-done");
    // what the check showed when the copy was made
    const text = originCheckText(origin.check);
    const rows = (origin.check?.differences || []).map(differenceRow);
    sheetOriginCheckText.textContent = text;
    checkRows.replaceChildren(...rows.map(differenceTr));
    checkToggle.hidden = !rows.length; // nothing to show without a list
    showCheckTable(false);
    sheetOriginCheck.hidden = !text;
  } catch {
    // only a hint: the sheet works without it
  }
}

function hideOrigin() {
  stepOrigin.classList.remove("is-done");
  originLine.hidden = true;
  sheetOriginCheck.hidden = true;
  showCheckTable(false);
}

// the differences under the three steps, the whole header wide: long
// paths and values don't fit step 1
function showCheckTable(on) {
  checkTable.hidden = !on;
  checkToggle.setAttribute("aria-expanded", String(on));
  checkToggle.textContent = on ? "Hide" : "Show";
}

// Where ("Step 1, cleaning: cleaning 1, time [minute]"), then the two sides. A path
// breaks only after a "." or "/", a value not at all (cut, the whole of
// it in the tooltip).
function differenceTr(row) {
  const tr = document.createElement("tr");
  const where = document.createElement("td");
  const entry = document.createElement("span");
  entry.className = "diff-entry";
  entry.append(...withBreaks(row.entry));
  where.append(entry);
  if (row.field) {
    where.append(": ");
    const field = document.createElement("span");
    field.className = "diff-field";
    field.append(...withBreaks(row.field));
    where.append(field);
  }
  tr.append(where);
  for (const value of [row.excel, row.nomad]) {
    const td = document.createElement("td");
    td.className = "diff-value";
    td.textContent = value;
    if (row.full) td.title = row.full;
    tr.append(td);
  }
  return tr;
}

function withBreaks(text) {
  return text.split(/(?<=[./])/).flatMap((part, i) => (i ? [document.createElement("wbr"), part] : [part]));
}

// the shown draft's batch and the Excel it was read from (`batchToSend`)
export function nextBatch(experiment) {
  return batchOf.entryId === experiment.entry_id ? batchOf.shown : null;
}

// --- rename ------------------------------------------------------------------

// The name edited in place of the heading: Enter or leaving the field
// saves, Escape cancels. A failed rename shows the old name and says why.
// A refresh of the header leaves an open rename alone; switching sheets
// ends it.
function startRename() {
  const experiment = selectedExperiment();
  if (!experiment || renaming) return;
  closeMore();
  renameInput.value = experiment.name || "";
  fitRename();
  switchEl.hidden = true;
  renameInput.hidden = false;
  renameInput.focus();
  renameInput.select();
}

// the field is as wide as its text, like the heading it stands in for
function fitRename() {
  renameInput.style.width = Math.max(12, renameInput.value.length + 2) + "ch";
}

function endRename() {
  renameInput.hidden = true;
  switchEl.hidden = false;
}

// `leaving`: the field lost focus, so a blank cancels instead of holding
// the focus, and the focus is not moved afterwards
async function saveRename(leaving = false) {
  const experiment = selectedExperiment();
  if (!experiment || renaming) return;
  const choice = renameChoice(experiment.name, renameInput.value);
  if (choice.action === "keep" || (choice.action === "refuse" && leaving)) {
    endRename();
    if (!leaving) focusName();
    return;
  }
  if (choice.action === "refuse") {
    showError("Give the draft a name.");
    return;
  }
  clearError();
  renaming = true;
  renameInput.disabled = true;
  try {
    const res = await fetch(experimentUrl(experiment, "name"), {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: choice.name }),
    });
    if (!res.ok) {
      showError("Could not rename the draft: " + await errorDetail(res));
      return;
    }
    const renamed = await res.json();
    // the menu, the downloads and the header all read the list
    setExperiments(withRenamed(experiments, renamed));
    if (selectedExperiment()?.entry_id === experiment.entry_id) {
      sheetNameEl.textContent = renamed.name;
    }
  } catch (err) {
    showError("Network error: " + err.message);
  } finally {
    renaming = false;
    renameInput.disabled = false;
    endRename();
    if (!leaving) focusName();
  }
}

// --- selection ---------------------------------------------------------------

function select(entryId) {
  endRename();
  const experiment = experimentsById[entryId];
  selectedId = experiment && !experiment.sent ? entryId : "";
  try {
    localStorage.setItem(SELECTED_EXPERIMENT_KEY, selectedId);
  } catch { /* ignore */ }
  closeMenu();
  closeMore();
  // no draft open: the start panel lists the drafts and the batches
  showStart(!selectedId);
  selectionHandler(selectedExperiment());
}

// Keyed by entry_id: an upload can hold more than one InputCollection
// entry, so upload_id alone would collide.
function setExperiments(list) {
  experiments = list;
  experimentsById = {};
  for (const experiment of list) experimentsById[experiment.entry_id] = experiment;
}

// What the shown draft was found to be: sent (listed as sent from now,
// it stays shown) or not (its batch upload was deleted since). The
// list's own record names the batch; GET .../sent's does not
export function markSent(entryId, sent) {
  const experiment = experimentsById[entryId];
  if (!experiment || Boolean(experiment.sent) === Boolean(sent)) return;
  experiment.sent = sent;
  if (!startPanel.hidden) draftList.replaceChildren(...experiments.map(draftItem));
}

export async function loadExperiments() {
  const res = await fetch("api/input-collections");
  if (!res.ok) {
    showError("Could not load your drafts: " + await errorDetail(res));
    return;
  }
  const data = await res.json();
  setExperiments(data.input_collections);
  let remembered = null;
  try { remembered = localStorage.getItem(SELECTED_EXPERIMENT_KEY); } catch { /* ignore */ }
  // restoring the selection announces it like a click, so an unfinished
  // job resumes its polling (reload-proof progress)
  select(remembered || "");
}

// --- the drafts menu, under the name ----------------------------------------

function menuItem(experiment) {
  const li = document.createElement("li");
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "sheet-menu-item";
  if (experiment.entry_id === selectedId) btn.setAttribute("aria-current", "true");
  const name = document.createElement("span");
  name.className = "sheet-menu-name";
  name.textContent = experiment.name || experiment.upload_id;
  const when = document.createElement("span");
  when.className = "sheet-menu-when";
  when.textContent = experiment.sent ? sentText(experiment.sent) : madeText(experiment.created);
  btn.append(name, when);
  btn.disabled = Boolean(experiment.sent);
  if (experiment.sent) btn.title = "Sent to NOMAD: it opens no more";
  btn.addEventListener("click", () => {
    select(experiment.entry_id);
    focusName();
  });
  li.append(btn);
  return li;
}

function openMenu() {
  closeMore();
  sheetsSearch.value = "";
  fillMenu();
  sheetsMenu.hidden = false;
  sheetsBtn.setAttribute("aria-expanded", "true");
  sheetsSearch.focus();
}

// the drafts with every word searched for
function fillMenu() {
  const query = sheetsSearch.value;
  const shown = experiments.filter((e) => batchMatches(e.name || e.upload_id, query));
  sheetsList.replaceChildren(...shown.map(menuItem));
  if (!shown.length) {
    const li = document.createElement("li");
    li.className = "sheet-menu-none";
    li.textContent = experiments.length ? "No draft matches." : "No drafts yet.";
    sheetsList.append(li);
  }
}

function closeMenu() {
  sheetsMenu.hidden = true;
  sheetsBtn.setAttribute("aria-expanded", "false");
}

// the name, or ⋯ while a recording locks it
function focusName() {
  (sheetsBtn.disabled ? moreBtn : sheetsBtn).focus();
}

function openMore() {
  closeMenu();
  moreMenu.hidden = false;
  moreBtn.setAttribute("aria-expanded", "true");
  moreMenu.querySelector(".sheet-menu-item:not([hidden])")?.focus();
}

function closeMore() {
  moreMenu.hidden = true;
  moreBtn.setAttribute("aria-expanded", "false");
}

function sentText(sent) {
  return sent.name ? "sent as " + sent.name : "sent";
}

// --- start a draft ---------------------------------------------------------

// The start panel stands in for the header while no draft is open: the
// drafts to continue, the batches to start one from. With a draft open
// it is "New draft": the batches only, closed again by Cancel.
function showStart(on) {
  startPanel.hidden = !on;
  closeStartBtn.hidden = !selectedId;
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
  if (!on) {
    stopBatches();
    return;
  }
  loadBatches(newFromBatch);
  draftsSection.hidden = Boolean(selectedId) || experiments.length === 0;
  draftList.replaceChildren(...experiments.map(draftItem));
}

function draftItem(experiment) {
  const li = document.createElement("li");
  li.className = "batch-item";
  const name = document.createElement("span");
  name.className = "batch-name";
  name.textContent = experiment.name || experiment.upload_id;
  const meta = document.createElement("span");
  meta.className = "batch-meta";
  li.append(name, meta);
  if (experiment.sent) {
    li.classList.add("is-sent");
    const link = document.createElement("a");
    link.href = experiment.sent.upload_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = sentText(experiment.sent);
    link.title = "The batch it was sent as, in NOMAD";
    meta.append(link);
    return li;
  }
  meta.textContent = madeText(experiment.created);
  if (experiment.entry_id === selectedId) {
    li.classList.add("is-current");
    meta.append(meta.textContent ? ", open now" : "open now");
    return li;
  }
  const open = document.createElement("button");
  open.type = "button";
  open.className = "btn btn-outlined btn-small batch-copy";
  open.textContent = "Open";
  open.addEventListener("click", () => {
    if (locked) {
      showError("Stop the recording first.");
      return;
    }
    select(experiment.entry_id);
    focusName();
  });
  li.append(open);
  return li;
}

// A new draft with a copy of a batch's Excel from NOMAD.
async function newFromBatch(batch, button) {
  if (locked || uploading) {
    showError(locked ? "Stop the recording first." : "Wait: a draft is being made.");
    return;
  }
  clearError();
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
  const chosen = await askCopy(batch, "");
  if (!chosen) return;
  // a recording may have started while the dialog was open
  if (locked || uploading) {
    showError(locked ? "Stop the recording first." : "Wait: a draft is being made.");
    return;
  }
  uploading = true;
  button.disabled = true;
  try {
    const res = await fetch("api/input-collections/from-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        upload_id: batch.upload_id,
        entry_id: batch.entry_id,
        name: chosen.name,
        check: chosen.check,
      }),
    });
    if (await shownProblems(res)) return;
    if (!res.ok) {
      showError("Could not copy the batch: " + await errorDetail(res));
      return;
    }
    const created = await res.json();
    setExperiments([created, ...experiments]);
    select(created.entry_id);
    focusName(); // the panel, and the button clicked, are gone
  } catch (err) {
    showError("Network error: " + err.message);
  } finally {
    uploading = false;
    button.disabled = false;
  }
}

// why sand can't use the batch's Excel, verbatim in the start panel;
// false if the response is no refusal of that kind
async function shownProblems(res) {
  if (res.status !== 422) return false;
  const body = await res.clone().json().catch(() => null);
  const problems = body?.detail?.problems;
  if (!Array.isArray(problems)) return false;
  for (const problem of problems) {
    const li = document.createElement("li");
    li.textContent = problem;
    sheetProblems.append(li);
  }
  sheetProblems.hidden = false;
  showError("This batch's Excel can't be used for a draft; see the problems listed.");
  return true;
}

export function initExperiments() {
  sheetsBtn.addEventListener("click", () => {
    if (sheetsMenu.hidden) openMenu();
    else closeMenu();
  });
  sheetsSearch.addEventListener("input", fillMenu);
  checkToggle.addEventListener("click", () => showCheckTable(checkTable.hidden));
  moreBtn.addEventListener("click", () => {
    if (moreMenu.hidden) openMore();
    else closeMore();
  });
  document.addEventListener("click", (event) => {
    if (!sheetsMenu.hidden && !event.target.closest(".sheet-switch")) closeMenu();
    if (!moreMenu.hidden && !event.target.closest(".sheet-more")) closeMore();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!sheetsMenu.hidden) {
      // in the search, Escape first clears the words
      if (event.target === sheetsSearch && sheetsSearch.value) return;
      closeMenu();
      focusName();
    } else if (!moreMenu.hidden) {
      closeMore();
      moreBtn.focus();
    } else if (selectedId && !startPanel.hidden && !event.target.closest("dialog")) {
      // like Cancel; in a search with words, Escape first clears them
      if (event.target.type === "search" && event.target.value) return;
      showStart(false);
      focusName();
    }
  });
  renameBtn.addEventListener("click", startRename);
  renameInput.addEventListener("input", fitRename);
  renameInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveRename();
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation(); // not also closing the New draft panel
      endRename();
      focusName();
    }
  });
  // hiding the field blurs it too: only a field still shown saves
  renameInput.addEventListener("blur", () => {
    if (!renameInput.hidden && !renameInput.disabled) saveRename(true);
  });
  newDraftBtn.addEventListener("click", () => {
    closeMenu();
    if (startPanel.hidden) showStart(true);
    document.getElementById("batch-search").focus();
  });
  closeStartBtn.addEventListener("click", () => {
    showStart(false);
    focusName();
  });
  initBatches();
}
