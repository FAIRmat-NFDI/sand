// The sheet header: the open sheet's name, what tells it from the other
// sheets and its layer stack (from the sheet view), the "Other sheets"
// list, and the drop zone that uploads a new sheet. Other parts react to the selection through the handler
// set with onExperimentSelected. In code a sheet is still an experiment
// (an InputCollection entry in NOMAD); on the page it is a sheet.

import { errorDetail, experimentUrl } from "./api.js";
import { differenceLine, originCheckText } from "./batch-check-logic.js";
import { loadBatches } from "./batches.js";
import { askCopy } from "./copy-dialog.js";
import {
  isSheetFile, metaLines, nameFromFile, renameChoice, uploadedText, withRenamed,
} from "./sheet-header-logic.js";
import { layerStack } from "./overview-logic.js";
import { clearError, showError } from "./ui.js";

const header = document.getElementById("sheet-header");
const sheetNameEl = document.getElementById("sheet-name");
const renameBtn = document.getElementById("rename-btn");
const renameInput = document.getElementById("sheet-name-edit");
const sheetLink = document.getElementById("sheet-link");
const sheetOrigin = document.getElementById("sheet-origin");
const sheetOriginCheck = document.getElementById("sheet-origin-check");
const sheetOriginCheckText = document.getElementById("sheet-origin-check-text");
const sheetOriginCheckList = document.getElementById("sheet-origin-check-list");
const sheetMeta = document.getElementById("sheet-meta");
const sheetStack = document.getElementById("sheet-stack");
const sheetsBtn = document.getElementById("sheets-btn");
const sheetsBtnLabel = document.getElementById("sheets-btn-label");
const sheetsMenu = document.getElementById("sheets-menu");
const uploadPanel = document.getElementById("sheet-upload");
const dropZone = document.getElementById("drop-zone");
const dropText = document.getElementById("drop-text");
const sheetFile = document.getElementById("sheet-file");
const sheetNameInput = document.getElementById("sheet-name-input");
const uploadBtn = document.getElementById("upload-sheet-btn");
const cancelUploadBtn = document.getElementById("cancel-upload-btn");
const sheetProblems = document.getElementById("sheet-problems");
const SELECTED_EXPERIMENT_KEY = "sand.selectedExperiment";

let experiments = []; // newest first, as listed
let experimentsById = {};
let selectedId = "";
let selectionHandler = () => {};
let locked = false; // a recording runs: no switching, no new sheet
let uploading = false;
let renaming = false; // a rename request is on its way
let chosenFile = null; // the file dropped or chosen, not uploaded yet
let originFor = null; // entry id of the sheet whose origin is shown or loading

export function selectedExperiment() {
  return experimentsById[selectedId] || null;
}

export function requireExperiment() {
  const experiment = selectedExperiment();
  if (!experiment) {
    showError("Open a sheet first, or upload one.");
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
  uploadBtn.disabled = on;
  if (on) closeMenu();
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
  if (!experiment) {
    sheetNameEl.textContent = "";
    sheetLink.hidden = true;
    sheetOrigin.hidden = true;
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
    renderParts(sheetMeta, view === null ? ["Made without a sheet: nothing to update here."] : []);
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
    sheetOrigin.textContent = "Copied from " + origin.name;
    sheetOrigin.href = origin.upload_url;
    sheetOrigin.hidden = false;
    // what the check showed when the copy was made
    const text = originCheckText(origin.check);
    const lines = (origin.check?.differences || []).map(differenceLine);
    sheetOriginCheckText.textContent = "(" + text + ")";
    sheetOriginCheckList.replaceChildren(...lines.map((line) => {
      const li = document.createElement("li");
      li.textContent = line;
      return li;
    }));
    // nothing to open without a list
    sheetOriginCheck.classList.toggle("no-list", !lines.length);
    sheetOriginCheck.open = false;
    sheetOriginCheck.hidden = !text;
  } catch {
    // only a hint: the sheet works without it
  }
}

function hideOrigin() {
  sheetOrigin.hidden = true;
  sheetOriginCheck.hidden = true;
}

// --- rename ------------------------------------------------------------------

// The name edited in place of the heading: Enter or leaving the field
// saves, Escape cancels. A failed rename shows the old name and says why.
// A refresh of the header leaves an open rename alone; switching sheets
// ends it.
function startRename() {
  const experiment = selectedExperiment();
  if (!experiment || renaming) return;
  renameInput.value = experiment.name || "";
  fitRename();
  sheetNameEl.hidden = true;
  renameBtn.hidden = true;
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
  sheetNameEl.hidden = false;
  renameBtn.hidden = false;
}

// `leaving`: the field lost focus, so a blank cancels instead of holding
// the focus, and the focus is not moved afterwards
async function saveRename(leaving = false) {
  const experiment = selectedExperiment();
  if (!experiment || renaming) return;
  const choice = renameChoice(experiment.name, renameInput.value);
  if (choice.action === "keep" || (choice.action === "refuse" && leaving)) {
    endRename();
    if (!leaving) renameBtn.focus();
    return;
  }
  if (choice.action === "refuse") {
    showError("Give the sheet a name.");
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
      showError("Could not rename the sheet: " + await errorDetail(res));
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
    if (!leaving) renameBtn.focus();
  }
}

// --- selection ---------------------------------------------------------------

function select(entryId) {
  endRename();
  selectedId = experimentsById[entryId] ? entryId : "";
  try {
    localStorage.setItem(SELECTED_EXPERIMENT_KEY, selectedId);
  } catch { /* ignore */ }
  closeMenu();
  showUpload(!selectedId);
  sheetsBtnLabel.textContent = selectedId ? "Other sheets" : "Your sheets";
  sheetsBtn.hidden = experiments.length === 0;
  selectionHandler(selectedExperiment());
}

// Keyed by entry_id: an upload can hold more than one InputCollection
// entry, so upload_id alone would collide.
function setExperiments(list) {
  experiments = list;
  experimentsById = {};
  for (const experiment of list) experimentsById[experiment.entry_id] = experiment;
}

export async function loadExperiments() {
  const res = await fetch("api/input-collections");
  if (!res.ok) {
    showError("Could not load your sheets: " + await errorDetail(res));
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

// --- the Other sheets menu ---------------------------------------------------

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
  when.textContent = uploadedText(experiment.created);
  btn.append(name, when);
  btn.addEventListener("click", () => {
    select(experiment.entry_id);
    sheetsBtn.focus();
  });
  li.append(btn);
  return li;
}

function openMenu() {
  sheetsMenu.replaceChildren(...experiments.map(menuItem));
  const li = document.createElement("li");
  li.className = "sheet-menu-new";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "sheet-menu-item";
  const icon = document.createElement("span");
  icon.className = "material-icons";
  icon.textContent = "upload_file";
  btn.append(icon, "Upload a new sheet");
  btn.addEventListener("click", () => {
    closeMenu();
    showUpload(true);
    dropZone.focus();
  });
  li.append(btn);
  sheetsMenu.append(li);
  sheetsMenu.hidden = false;
  sheetsBtn.setAttribute("aria-expanded", "true");
  (sheetsMenu.querySelector("[aria-current]") || sheetsMenu.querySelector("button"))?.focus();
}

function closeMenu() {
  sheetsMenu.hidden = true;
  sheetsBtn.setAttribute("aria-expanded", "false");
}

// --- upload ------------------------------------------------------------------

// The upload panel stands in for the header while no sheet is open; it
// can be dismissed only when there is a sheet to go back to.
function showUpload(on) {
  uploadPanel.hidden = !on;
  cancelUploadBtn.hidden = !selectedId;
  if (on) loadBatches(newFromBatch);
  else resetUpload();
}

function resetUpload() {
  chosenFile = null;
  sheetFile.value = "";
  sheetNameInput.value = "";
  sheetNameInput.placeholder = "Name of the sheet (defaults to the file's or batch's)";
  dropText.textContent = "Drop the Excel sheet here, or";
  dropZone.classList.remove("has-file");
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
}

function takeFile(file) {
  clearError();
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
  if (!file) return;
  if (!isSheetFile(file.name)) {
    showError("Only an Excel sheet (.xlsx) can be updated here.");
    return;
  }
  chosenFile = file;
  dropText.textContent = file.name;
  dropZone.classList.add("has-file");
  sheetNameInput.placeholder = nameFromFile(file.name) || "Name of the sheet";
}

// A sheet becomes an experiment whose updates edit it. A refused sheet
// shows the problems verbatim, under the drop zone.
async function uploadSheet() {
  // Enter in the name field comes here too: the same guards as the button
  if (locked || uploading) return;
  clearError();
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
  if (!chosenFile) {
    showError("Choose the Excel sheet to update.");
    return;
  }
  const form = new FormData();
  form.append("file", chosenFile);
  form.append("name", sheetNameInput.value.trim());
  uploading = true;
  uploadBtn.disabled = true;
  try {
    const res = await fetch("api/input-collections/from-sheet", { method: "POST", body: form });
    if (await shownProblems(res)) return;
    if (!res.ok) {
      showError("Could not upload the sheet: " + await errorDetail(res));
      return;
    }
    const created = await res.json();
    setExperiments([created, ...experiments]);
    select(created.entry_id);
  } catch (err) {
    showError("Network error: " + err.message);
  } finally {
    uploading = false;
    uploadBtn.disabled = locked;
  }
}

// A new sheet with a copy of a batch's Excel from NOMAD, checked as an
// uploaded sheet is.
async function newFromBatch(batch, button) {
  if (locked || uploading) {
    showError(locked ? "Stop the recording first." : "Wait: a sheet is being made.");
    return;
  }
  clearError();
  sheetProblems.replaceChildren();
  sheetProblems.hidden = true;
  const chosen = await askCopy(batch, sheetNameInput.value.trim());
  if (!chosen) return;
  // a recording may have started while the dialog was open
  if (locked || uploading) {
    showError(locked ? "Stop the recording first." : "Wait: a sheet is being made.");
    return;
  }
  uploading = true;
  button.disabled = true;
  uploadBtn.disabled = true;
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
  } catch (err) {
    showError("Network error: " + err.message);
  } finally {
    uploading = false;
    button.disabled = false;
    uploadBtn.disabled = locked;
  }
}

// a refused sheet's problems, verbatim under the drop zone; false if the
// response is no refusal of that kind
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
  showError("The sheet cannot be updated as it is; see the problems under the drop zone.");
  return true;
}

export function initExperiments() {
  sheetsBtn.addEventListener("click", () => {
    if (sheetsMenu.hidden) openMenu();
    else closeMenu();
  });
  document.addEventListener("click", (event) => {
    if (!sheetsMenu.hidden && !event.target.closest(".sheet-switch")) closeMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !sheetsMenu.hidden) {
      closeMenu();
      sheetsBtn.focus();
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
      endRename();
      renameBtn.focus();
    }
  });
  // hiding the field blurs it too: only a field still shown saves
  renameInput.addEventListener("blur", () => {
    if (!renameInput.hidden && !renameInput.disabled) saveRename(true);
  });
  cancelUploadBtn.addEventListener("click", () => showUpload(false));
  uploadBtn.addEventListener("click", uploadSheet);
  sheetFile.addEventListener("change", () => takeFile(sheetFile.files[0]));
  document.getElementById("choose-sheet-btn").addEventListener("click", () => sheetFile.click());
  // the file button inside the zone opens the picker; the zone itself too
  dropZone.addEventListener("click", (event) => {
    if (event.target.closest("button, input")) return;
    sheetFile.click();
  });
  for (const type of ["dragenter", "dragover"]) {
    dropZone.addEventListener(type, (event) => {
      event.preventDefault();
      dropZone.classList.add("drag-over");
    });
  }
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("drag-over");
    takeFile(event.dataTransfer?.files?.[0]);
  });
  sheetNameInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") uploadSheet();
  });
}
