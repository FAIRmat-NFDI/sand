// The Inputs card: every recording/note of the experiment, the updates
// of its sheet in the order they were made (the time is fixed). Clicking
// a row turns its text into an editor in place (one row at a time);
// clicking its label renames it (free text, for scanning the list).
// Under each input, once a job ran, its report: what it changes, a tick
// per ready edit. Deciding goes in rounds (#208): untick (round.js),
// revise or delete, each recomputed by itself, then Confirm all
// (edit-mode.js). An input behind the last Confirm all is locked until
// Reset all.

import { errorDetail, experimentUrl, postJson } from "./api.js";
import {
  inputState, missingText, outdatedEntries, previewNotes, problemLines, problemShort, resetNote, rewriteWarning,
} from "./edit-logic.js";
import { selectedExperiment } from "./experiments.js";
import { editReported, reportEdit, untickWhy } from "./feedback.js";
import {
  isRestored, isUnticked, keepRejected, onRoundChange, restore, tick, untick, untickReason,
} from "./round.js";
import { clearError, confirmDialog, showEntryLink, showError } from "./ui.js";

const inputsList = document.getElementById("inputs-list");
const inputsCount = document.getElementById("inputs-count");
const refreshInputsBtn = document.getElementById("refresh-inputs-btn");
const editsOnlyBtn = document.getElementById("edits-only-btn");
const EDITS_ONLY_KEY = "sand.inputs.editsOnly";

// the job's reports by entry id, whether a job runs, the updates the
// running job reported already (null: no job runs), whether edits can
// be decided here (a sheet is open), and what the last round changed:
// {changed: Set of entry ids, lost: {entry id: [lines]}}
let reports = {};
let jobRunning = false;
// the input the running job asks the model about (status.asking)
let asking = null;
let fresh = null;
let decidable = false;
let marks = { changed: new Set(), lost: {} };
const inputsListeners = []; // each gets (experiment, items) after every load
let sheetListener = () => {}; // gets (experiment, data) of every load, rendered or not
// the last rendered list, re-rendered when the reports change; a change
// that arrives while an editor is open renders when the editor closes
let shown = null;
let renderPending = false;

let inputsGeneration = 0;
let inputsRefreshTimer = null;
// {item, experiment, li, textEl, editor, saveBtn} while a row is edited
let revising = null;
// while a label editor is open, list re-renders are held off so the
// input field is not wiped mid-edit (same for a revision editor)
let inlineEditing = false;
let readOnly = false; // the sheet was sent: shown, not changed

function inputUrl(experiment, item, path) {
  return experimentUrl(experiment, "inputs/" + encodeURIComponent(item.entry_id) + "/" + path);
}

function inputTime(item) {
  if (!item.datetime) return "";
  const parsed = new Date(item.datetime);
  if (Number.isNaN(parsed.getTime())) return "";
  const time = parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (parsed.toDateString() === new Date().toDateString()) return time;
  return parsed.toLocaleDateString([], { month: "short", day: "numeric" }) + " " + time;
}

function inputDescription(item) {
  return (item.kind === "audio" ? "recording" : "note")
    + (inputTime(item) ? " from " + inputTime(item) : "");
}

// --- label edit ------------------------------------------------------------

function beginLabelEdit(labelBtn, item, experiment) {
  if (inlineEditing) return;
  inlineEditing = true;
  const editor = document.createElement("input");
  editor.type = "text";
  editor.className = "input-label-edit";
  editor.placeholder = "Label";
  editor.setAttribute("aria-label", "Label of the " + inputDescription(item));
  editor.value = item.label || "";
  editor.addEventListener("click", (e) => e.stopPropagation());
  let done = false;
  const finish = (refresh) => {
    if (done) return;
    done = true;
    inlineEditing = false;
    editor.replaceWith(labelBtn);
    if (renderPending) renderIfIdle();
    // the server returns once NOMAD reprocessed the entry
    if (refresh) startInputsRefresh(experiment);
  };
  let saving = false;
  const commit = async () => {
    // disabling the focused editor below fires blur -> commit again
    if (done || saving) return;
    const label = editor.value.trim();
    if (label === (item.label || "")) {
      finish(false);
      return;
    }
    clearError();
    saving = true;
    editor.disabled = true;
    const why = await postJson(inputUrl(experiment, item, "label"), { label });
    if (why) showError("Could not change the label: " + why);
    finish(!why);
  };
  editor.addEventListener("keydown", (e) => {
    if (e.key === "Enter") commit();
    if (e.key === "Escape") finish(false);
  });
  editor.addEventListener("blur", commit);
  labelBtn.replaceWith(editor);
  editor.focus();
}

// --- revision in place -----------------------------------------------------

async function beginRevision(item, experiment, tile, textNode) {
  if (revising && revising.item.entry_id === item.entry_id) return;
  // a revision already being saved is not lost by switching: no prompt
  if (revising && !revising.saveBtn.disabled
      && revising.editor.value.trim() !== (revising.item.text || "").trim()
      && !await confirmDialog("Discard the unsaved revision and open this input?", "Discard")) {
    return;
  }
  endRevision();
  // closing the other editor may have rendered the list anew: the
  // tile clicked is then replaced (or gone meanwhile)
  let li = tile;
  let textEl = textNode;
  if (!li.isConnected) {
    li = inputsList.querySelector(`[data-entry-id="${CSS.escape(item.entry_id)}"]`);
    textEl = li?.querySelector(".input-text");
    if (!li || !textEl) return;
  }

  const box = document.createElement("div");
  box.className = "input-revise";
  // clicks inside must not re-trigger the tile's own click
  box.addEventListener("click", (e) => e.stopPropagation());

  const editor = document.createElement("textarea");
  editor.className = "input-revise-text";
  editor.value = item.text || "";
  editor.setAttribute("aria-label", "Revise the " + inputDescription(item));

  const actions = document.createElement("div");
  actions.className = "input-revise-actions";
  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary btn-small";
  saveBtn.textContent = "Save";
  saveBtn.addEventListener("click", saveRevision);
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-outlined btn-small";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => endRevision(true));
  actions.append(saveBtn, cancelBtn);

  editor.addEventListener("keydown", (e) => {
    if (e.key === "Escape") endRevision(true);
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) saveRevision();
  });

  box.append(editor, actions);
  textEl.replaceWith(box);
  li.classList.add("selected");
  // no confirming words that are about to change
  for (const el of li.querySelectorAll(".input-report button, .input-report input")) el.disabled = true;
  revising = { item, experiment, li, textEl, editor, saveBtn };
  // fit the whole text, capped by the CSS max-height
  editor.style.height = editor.scrollHeight + 2 + "px";
  editor.focus();
}

// refocus: the editor held focus, so keyboard users would otherwise
// fall back to the page start (not wanted when switching tiles)
function endRevision(refocus = false) {
  if (!revising) return;
  const { li, textEl, editor } = revising;
  revising = null;
  editor.parentElement.replaceWith(textEl);
  li.classList.remove("selected");
  // the ticks and buttons back as they were: the tiles rendered anew
  renderPending = true;
  renderIfIdle();
  if (refocus) inputsList.querySelector(`[data-entry-id="${CSS.escape(li.dataset.entryId)}"]`)?.focus();
}

async function saveRevision() {
  if (!revising || revising.saveBtn.disabled) return;
  const { item, experiment, editor, saveBtn } = revising;
  const text = editor.value.trim();
  if (text === (item.text || "").trim()) {
    // unchanged: save nothing - a stored revision must mean a human
    // actually changed something
    endRevision(true);
    return;
  }
  // disabled while the warning is open too: no second save
  saveBtn.disabled = true;
  const warning = rewriteWarning("revise", shown?.items || [], reports, item.entry_id);
  if (warning && !await confirmDialog(warning, "Save")) {
    saveBtn.disabled = false;
    return;
  }
  clearError();
  const why = await postJson(inputUrl(experiment, item, "text"), { text });
  saveBtn.disabled = false;
  if (why) {
    showError("Could not save the revision: " + why);
    return;
  }
  // the save can outlive its editor (cancelled or another tile opened
  // meanwhile): only close the editor it came from
  if (revising?.editor === editor) endRevision(true);
  // the server returns once NOMAD reprocessed the entry
  startInputsRefresh(experiment);
}

// --- delete ----------------------------------------------------------------

async function deleteInput(item, experiment, button) {
  const what = item.kind === "audio"
    ? "Delete this " + inputDescription(item) + "? Its audio and transcript are deleted from NOMAD."
    : "Delete this " + inputDescription(item) + "? It is deleted from NOMAD.";
  const warning = rewriteWarning("delete", shown?.items || [], reports, item.entry_id);
  if (!await confirmDialog(warning ? what + " " + warning : what, "Delete")) return;
  // its open editor would hold off the list refresh and could still save
  if (revising?.item.entry_id === item.entry_id) endRevision();
  clearError();
  button.disabled = true;
  try {
    const res = await fetch(
      experimentUrl(experiment, "inputs/" + encodeURIComponent(item.entry_id)),
      { method: "DELETE" },
    );
    if (!res.ok) showError("Delete failed: " + await errorDetail(res));
  } catch (err) {
    showError("Network error: " + err.message);
  }
  // also after a failure: the list shows what is left
  startInputsRefresh(experiment);
}

// --- edit mode: the report under an input --------------------------------------

// the cells of an edit row: column, old → new, samples
function renderEditCells(edit) {
  const column = document.createElement("span");
  column.className = "report-column";
  column.textContent = edit.column;
  const change = document.createElement("span");
  change.className = "report-change";
  const oldValue = document.createElement("span");
  oldValue.className = "report-old";
  oldValue.textContent = edit.old;
  const newValue = document.createElement("span");
  newValue.className = "report-new";
  newValue.textContent = edit.new;
  change.append(oldValue, " → ", newValue);
  const samples = document.createElement("span");
  samples.className = "report-samples";
  samples.textContent = edit.samples;
  if (edit.unchanged) {
    const kept = document.createElement("span");
    kept.className = "report-unchanged";
    kept.textContent = edit.unchanged;
    samples.append(kept);
  }
  return [column, change, samples];
}

// "This edit is wrong": a report for #172, the edit itself unchanged
function wrongFlag(edit) {
  const flag = document.createElement("button");
  flag.type = "button";
  flag.className = "btn btn-icon report-wrong";
  flag.dataset.key = edit.key;
  const icon = document.createElement("span");
  icon.className = "material-icons";
  flag.append(icon);
  const show = (reported) => {
    icon.textContent = reported ? "flag" : "outlined_flag";
    flag.classList.toggle("reported", reported);
    flag.disabled = reported;
    flag.title = reported ? "Reported as wrong" : "This edit is wrong";
    flag.setAttribute("aria-label", flag.title + ": " + edit.line);
  };
  show(editReported(edit.key));
  flag.addEventListener("click", async () => {
    if (await reportEdit(edit)) show(true);
  });
  return flag;
}

// The tick of an edit: ticked, Confirm all confirms it; unticked, it is
// rejected on the recompute, with an optional reason asked at once (the
// recompute waits for the answer). A rejected edit ticked again is taken
// back on the recompute. `wait`: why it may not change now.
function tickBox(edit, entry, rejected, wait) {
  const cell = document.createElement("span");
  cell.className = "report-tick";
  const label = document.createElement("label");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = rejected ? isRestored(edit.key) : !isUnticked(edit.key);
  box.disabled = Boolean(wait) || !decidable;
  label.title = wait || (rejected
    ? "Rejected: tick it to take the rejection back"
    : "Untick it to reject it");
  box.addEventListener("change", () => {
    if (rejected) {
      if (box.checked) restore(edit, entry);
      else keepRejected(edit.key);
    } else if (box.checked) {
      tick(edit.key);
    } else {
      // the reason first: the untick starts the recompute. Closed
      // without one, it is unticked all the same
      untickWhy(edit).then((given) => untick(edit, entry, given || undefined));
    }
  });
  const word = document.createElement("span");
  word.className = rejected && !isRestored(edit.key) ? "report-rejected" : "report-tick-word";
  word.textContent = rejected
    ? (isRestored(edit.key) ? "ticked again" : "rejected")
    : (isUnticked(edit.key) ? "unticked" : "");
  label.append(box, word);
  cell.append(label);
  const why = untickReason(edit.key);
  if (why) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-text btn-small report-why";
    btn.textContent = why.reason || why.meant ? "why: given" : "why?";
    btn.title = "Say what is wrong with it (optional)";
    btn.addEventListener("click", async () => {
      const given = await untickWhy(edit);
      if (given && isUnticked(edit.key)) untick(edit, entry, given);
    });
    cell.append(btn);
  }
  return cell;
}

// The edits of a report, grouped under their step as the Sheet table
// groups them: a step heading, then one aligned row per edit with its
// state at the right: written (with the "Wrong" flag), or its tick;
// `wait`: why the ticks may not change now; `locked`: behind the last
// Confirm all, nothing changes.
function renderReport(report, wait, locked) {
  const box = document.createElement("div");
  box.className = "input-report";
  box.addEventListener("click", (e) => e.stopPropagation());
  const confirmed = new Set(report.confirmed || []);
  const since = new Set(report.confirmed_since || []);
  const held = new Set(report.held || []);
  const rejected = new Set(report.rejected || []);
  let step;
  for (const edit of report.ready || []) {
    if (edit.step !== step) {
      step = edit.step;
      const heading = document.createElement("div");
      heading.className = "report-step";
      heading.textContent = step;
      box.append(heading);
    }
    const row = document.createElement("div");
    row.className = "report-edit";
    row.append(...renderEditCells(edit));
    // one cell: the row's grid places its last child
    const state = document.createElement("span");
    state.className = "report-state";
    row.append(state);
    if (held.has(edit.key)) {
      const mark = document.createElement("span");
      mark.className = "report-confirmed report-writing";
      mark.textContent = "confirmed, waiting";
      mark.title = "Confirmed, waiting for the updates above";
      state.append(mark);
    } else if (confirmed.has(edit.key)) {
      const mark = document.createElement("span");
      mark.className = "report-confirmed" + (since.has(edit.key) ? " report-writing" : "");
      mark.textContent = since.has(edit.key) ? "writing..." : "written";
      state.append(mark, wrongFlag(edit));
    } else if (locked) {
      const mark = document.createElement("span");
      mark.className = "report-rejected";
      mark.textContent = rejected.has(edit.key) ? "rejected" : "";
      state.append(mark);
    } else {
      state.classList.add("report-decide");
      state.append(tickBox(edit, report.entry_id, rejected.has(edit.key), wait));
    }
    box.append(row);
    for (const check of edit.checks || []) {
      const p = document.createElement("p");
      p.className = "report-check";
      p.textContent = "Check: " + check;
      box.append(p);
    }
  }
  if (marks.changed.has(report.entry_id)) {
    const p = document.createElement("p");
    p.className = "report-note report-changed";
    p.textContent = "⟳ Changed by the last round: look at it again.";
    box.append(p);
  }
  for (const line of marks.lost[report.entry_id] || []) {
    const p = document.createElement("p");
    p.className = "report-note report-changed";
    p.textContent = "Your untick of “" + line + "” no longer applies: the edit changed. Look at it again.";
    box.append(p);
  }
  const reset = resetNote(report);
  if (reset) {
    const p = document.createElement("p");
    p.className = "report-note report-earlier";
    p.textContent = reset;
    box.append(p);
  }
  const problems = problemLines(report);
  for (const note of previewNotes(report)) {
    // edits only: a problem is its short line, the full lines are folded
    const short = problems.has(note) && problemShort(note);
    if (short) {
      const p = document.createElement("p");
      p.className = "report-note problem-text problem-short";
      p.textContent = short;
      box.append(p);
    }
    const p = document.createElement("p");
    p.className = problems.has(note) ? "report-note problem-text problem-full" : "report-note";
    p.textContent = note;
    box.append(p);
  }
  if (report.refused) {
    const p = document.createElement("p");
    p.className = "report-note problem-text";
    p.textContent = "Not written: " + report.refused;
    box.append(p);
  }
  return box;
}

// The job's reports (by entry id), from the Sheet card's polling.
// `canDecide`: false, nothing to decide (no sheet). `reported`: the
// entry ids the running job reported already. `roundMarks`: what the
// last round changed (see `marks`).
export function setReports(byEntry, running, canDecide, reported = null, roundMarks = null,
  askingEntry = null) {
  reports = byEntry;
  jobRunning = running;
  asking = running ? askingEntry : null;
  fresh = running ? reported || new Set() : null;
  decidable = canDecide;
  if (roundMarks) marks = roundMarks;
  renderIfIdle();
}

export function onSheetAnswer(fn) {
  sheetListener = fn;
}

export function addInputsListener(fn) {
  inputsListeners.push(fn);
}

// A sent sheet's inputs: read and flagged, not revised, relabelled,
// deleted or ticked.
export function setInputsReadOnly(flag) {
  if (readOnly === flag) return;
  readOnly = flag;
  if (flag) endRevision();
  renderIfIdle();
}

// an open editor is left alone (its field would be wiped); the render
// happens when it closes
function renderIfIdle() {
  if (!shown) return;
  if (inlineEditing || revising) {
    renderPending = true;
    return;
  }
  renderPending = false;
  renderInputs(shown.experiment, shown.items);
}

// --- list ------------------------------------------------------------------

function showInputsPlaceholder(message) {
  const li = document.createElement("li");
  li.className = "inputs-empty";
  li.textContent = message;
  inputsList.replaceChildren(li);
  inputsCount.textContent = "";
  shown = null;
}

function deleteButton(item, experiment) {
  const deleteBtn = document.createElement("button");
  deleteBtn.type = "button";
  deleteBtn.className = "btn btn-icon input-delete";
  deleteBtn.title = "Delete";
  deleteBtn.setAttribute("aria-label", "Delete the " + inputDescription(item));
  const deleteIcon = document.createElement("span");
  deleteIcon.className = "material-icons";
  deleteIcon.textContent = "close";
  deleteBtn.append(deleteIcon);
  deleteBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    deleteInput(item, experiment, deleteBtn);
  });
  return deleteBtn;
}

function renderInputs(experiment, items) {
  shown = { experiment, items };
  if (!items.length) {
    showInputsPlaceholder("No updates yet. Record one, or write a note.");
    return;
  }
  // a re-render replaces the tiles (every poll while a job runs): keep
  // keyboard focus on the same one, and the list where the user scrolled it
  const focusedId = inputsList.contains(document.activeElement)
    ? document.activeElement.closest(".input-tile")?.dataset.entryId
    : null;
  const scrolled = inputsList.scrollTop;
  let refocus = null;
  inputsList.replaceChildren();
  inputsCount.textContent = String(items.length);
  // read again first: below a change, or not reported by the running job.
  // While a job runs, only its own reports count: the last run's (one of
  // a deleted update too) are kept for display only
  const current = fresh
    ? Object.fromEntries(Object.entries(reports).filter(([id]) => fresh.has(id)))
    : reports;
  const outdated = outdatedEntries(items, current);
  for (const item of items) {
    const li = document.createElement("li");
    li.className = "input-tile";
    li.dataset.entryId = item.entry_id;
    // a report of other words (revised since) is not this update's
    const report = reports[item.entry_id];
    const reported = report && report.text === item.text;
    const waits = outdated.has(item.entry_id) || (fresh !== null && !fresh.has(item.entry_id));

    const meta = document.createElement("div");
    meta.className = "input-meta";
    const icon = document.createElement("span");
    icon.className = "material-icons";
    icon.textContent = item.kind === "audio" ? "mic" : "edit_note";
    const kind = document.createElement("span");
    kind.className = "input-kind";
    kind.textContent = item.kind === "audio" ? "Recording" : "Note";
    meta.append(icon, kind);
    const labelBtn = document.createElement("button");
    labelBtn.type = "button";
    labelBtn.className = "input-label" + (item.label ? "" : " empty");
    labelBtn.textContent = item.label || "+ label";
    labelBtn.title = readOnly ? "" : "Click to change the label";
    labelBtn.disabled = readOnly;
    labelBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      beginLabelEdit(labelBtn, item, experiment);
    });
    meta.append(labelBtn);
    // the time is when the update was made: not editable
    const when = document.createElement("span");
    when.className = "input-when";
    when.textContent = inputTime(item);
    meta.append(when);
    if (item.corrected) {
      const badge = document.createElement("span");
      badge.className = "input-badge";
      badge.textContent = "corrected";
      meta.append(badge);
    }
    if (item.transcribing && item.text) {
      const badge = document.createElement("span");
      badge.className = "input-badge";
      badge.textContent = "transcribing again";
      badge.title = "The new text replaces this one: wait for it before you change it";
      meta.append(badge);
    }
    // the state and the hover actions, at the right
    const right = document.createElement("span");
    right.className = "input-right";
    meta.append(right);
    if (item.locked) {
      const badge = document.createElement("span");
      badge.className = "input-badge";
      badge.textContent = "locked";
      badge.title = "Confirmed with Confirm all: Reset all to change it";
      meta.append(badge);
    }
    const state = inputState(item, report, jobRunning, decidable, waits, asking === item.entry_id);
    if (state) {
      const chip = document.createElement("span");
      chip.className = "input-state is-" + state.state;
      chip.textContent = state.label;
      right.append(chip);
    }
    const nomadLink = document.createElement("a");
    nomadLink.href = item.entry_url;
    nomadLink.target = "_blank";
    nomadLink.rel = "noopener noreferrer";
    nomadLink.className = "material-icons input-nomad-link";
    nomadLink.textContent = "open_in_new";
    nomadLink.title = "View on NOMAD";
    nomadLink.addEventListener("click", (e) => e.stopPropagation());
    right.append(nomadLink);
    // a locked update keeps its words: no editor, no delete
    if (!item.locked && !readOnly) right.append(deleteButton(item, experiment));

    const text = document.createElement("div");
    text.className = "input-text";
    if (item.text) {
      text.textContent = item.text;
    } else {
      text.textContent = missingText(item);
      text.classList.add("input-pending");
    }

    li.append(meta, text);
    if (reported) {
      // below a change the ticks still work, in the same round: read
      // again, an untick whose edit changed no longer applies (marked)
      const wait = jobRunning ? "The updates are being read" : "";
      li.append(renderReport(report, wait, item.locked || readOnly));
    }
    if (item.locked || item.transcribing || readOnly) {
      // locked, or its text is to come and would replace an edit
      li.classList.add("is-locked");
      inputsList.append(li);
      continue;
    }
    li.tabIndex = 0;
    li.setAttribute("aria-label", "Revise the " + inputDescription(item));
    li.addEventListener("click", () => beginRevision(item, experiment, li, text));
    li.addEventListener("keydown", (e) => {
      // only the tile itself: Enter/Space on its link or editor must
      // keep their own action
      if (e.target !== li || (e.key !== "Enter" && e.key !== " ")) return;
      e.preventDefault();
      beginRevision(item, experiment, li, text);
    });
    inputsList.append(li);
    if (item.entry_id === focusedId) refocus = li;
  }
  inputsList.scrollTop = scrolled;
  // after every tile is back: focus never scrolls the list
  refocus?.focus({ preventScroll: true });
}

// a refresh can outlive its experiment (a save finishing after the user
// switched), so check the selection as well as the generation
function inputsStillWanted(experiment, generation) {
  return generation === inputsGeneration
    && selectedExperiment()?.entry_id === experiment.entry_id;
}

async function loadInputs(experiment, generation) {
  if (!inputsStillWanted(experiment, generation)) return;
  let res = null;
  try {
    res = await fetch(experimentUrl(experiment, "inputs"));
  } catch { /* asked again below */ }
  if (!inputsStillWanted(experiment, generation)) return;
  if (!res || res.status >= 500) {
    // a hiccup: Download and Send wait for this answer
    inputsRefreshTimer = setTimeout(() => loadInputs(experiment, generation), 5000);
    return;
  }
  if (!res.ok) return;
  const data = await res.json().catch(() => null);
  if (!inputsStillWanted(experiment, generation) || !data) return;
  sheetListener(experiment, data);
  // the listener asked for the list anew
  if (!inputsStillWanted(experiment, generation)) return;
  if (inlineEditing || revising) {
    // don't wipe an open editor; try again shortly
    inputsRefreshTimer = setTimeout(() => loadInputs(experiment, generation), 3000);
    return;
  }
  renderInputs(experiment, data.inputs);
  for (const listener of inputsListeners) listener(experiment, data.inputs);
  // keep refreshing while the text of a recording is to come
  if (data.inputs.some((i) => i.transcribing)) {
    inputsRefreshTimer = setTimeout(() => loadInputs(experiment, generation), 5000);
  }
}

function stopInputsRefresh() {
  inputsGeneration += 1;
  if (inputsRefreshTimer) clearTimeout(inputsRefreshTimer);
  inputsRefreshTimer = null;
}

function startInputsRefresh(experiment, delayMs) {
  stopInputsRefresh();
  const generation = inputsGeneration;
  inputsRefreshTimer = setTimeout(
    () => loadInputs(experiment, generation), delayMs || 0);
}

// The shown experiment's list again (a Confirm all locked updates, a
// Reset all unlocked them, a job ended).
export function reloadInputs(experiment) {
  if (selectedExperiment()?.entry_id === experiment.entry_id) startInputsRefresh(experiment);
}

// The list for a newly selected experiment (or none).
export function showInputs(experiment) {
  endRevision();
  showInputsPlaceholder(experiment ? "Loading..." : "Open a draft to see its updates.");
  if (experiment) startInputsRefresh(experiment);
  else stopInputsRefresh();
}

// For the Record and Note cards: report the new entry's link in `el`
// and show the input in the list (audio rows start as "transcribing..."
// and the list keeps refreshing until text arrives).
// `response`: the fetch's Response, or the promise of it.
export async function reportNewInput(el, response, failPrefix, message, linkText) {
  const res = await response;
  if (!res.ok) {
    showError(failPrefix + ": " + await errorDetail(res));
    return false;
  }
  const data = await res.json();
  showEntryLink(el, message, data.entry_url, linkText);
  const experiment = selectedExperiment();
  if (experiment) startInputsRefresh(experiment, 1000);
  return true;
}

// "Edits only": the words and the header of every update folded away,
// the cards down to their edits, for a glance at what changes in the
// sheet. Remembered in this browser.
function showEditsOnly(on) {
  inputsList.classList.toggle("edits-only", on);
  // the label stays; the pressed state says the words are folded
  editsOnlyBtn.setAttribute("aria-pressed", String(on));
  editsOnlyBtn.title = on
    ? "Show the updates again, with their words"
    : "See only the edits of the updates";
}

export function initInputs() {
  onRoundChange(renderIfIdle);
  refreshInputsBtn.addEventListener("click", () => {
    const experiment = selectedExperiment();
    if (experiment) startInputsRefresh(experiment);
  });
  let editsOnly = false;
  try { editsOnly = localStorage.getItem(EDITS_ONLY_KEY) === "true"; } catch { /* ignore */ }
  showEditsOnly(editsOnly);
  editsOnlyBtn.addEventListener("click", () => {
    const on = editsOnlyBtn.getAttribute("aria-pressed") !== "true";
    showEditsOnly(on);
    try { localStorage.setItem(EDITS_ONLY_KEY, String(on)); } catch { /* ignore */ }
  });
}
