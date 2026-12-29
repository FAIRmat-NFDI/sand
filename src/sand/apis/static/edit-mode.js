// The Edits card: what the edit job did, Recompute, Confirm all and
// Reset all (downloading and sending the sheet: final-sheet.js). Deciding
// goes in rounds (#208): the ticks of the input tiles (inputs.js,
// round.js), revised, deleted and new updates start a recompute by
// themselves, about 2 s after the last change: it sends the round and
// reads the updates again, once. Confirm all confirms every ticked edit
// of a computed state and writes the sheet.
//
// The job's status file is polled, and selecting an experiment resumes
// an unfinished job's polling (reload-proof).
//
// What the card knows of the sheet it shows is in `sheet`, made anew each
// time one is opened. The user can open another one while a request is on
// its way: after every wait, ask `shown(experiment)` again.

import { errorDetail, experimentUrl, postJson } from "./api.js";
import {
  changedEntries, checkedKeys, confirmAllLabel, confirmQuestion, decisionCount, describeEditPhase,
  editSummary, failedReadKey, inputsToRead, lostUnticks, pendingKeys, readKey, recomputeDue, recomputeLabel,
  reportsByEntry, settled,
  freshReports, roundSnapshot, unchangedAbove, unwrittenKey, withRound, writtenEdits,
} from "./edit-logic.js";
import { showSheet } from "./experiments.js";
import {
  decidedHere, dropSheetAnswer, initFinalSheet, jobEnded, showFinalSheet, showFinalSheetButtons,
} from "./final-sheet.js";
import { setOverviewUpdates, showOverview } from "./overview.js";
import { addInputsListener, reloadInputs, setReports } from "./inputs.js";
import { labJob, showLab } from "./lab.js";
import {
  anyRound, clearRound, clearSent, onRoundChange, roundBody, roundEntries, roundFor, roundSize, sentUnticks,
} from "./round.js";
import { clearError, confirmDialog, showError } from "./ui.js";

const readAgainBtn = document.getElementById("read-again-btn");
const recomputeBtn = document.getElementById("recompute-btn");
const recomputeLabelEl = document.getElementById("recompute-label");
const resetBtn = document.getElementById("reset-decisions-btn");
const confirmAllBtn = document.getElementById("confirm-all-btn");
const confirmAllLabelEl = document.getElementById("confirm-all-label");
const applyStatus = document.getElementById("apply-status");
const applyResult = document.getElementById("apply-result");
const applySummary = document.getElementById("apply-summary");
const writtenTable = document.getElementById("written-table");
const writtenBody = writtenTable.querySelector("tbody");

const POLL_MS = 3000;
// changes made one after the other (updates said, unticks) go into one job
const SETTLE_MS = 2000;

// a job found failed before the inputs list arrived: its readKey is the
// list's, whatever it turns out to be (no restart on a reload)
const FAILED_BEFORE_INPUTS = Symbol("failed");
const NO_KEPT = { notes: new Set(), job: null };
const NO_MARKS = { changed: new Set(), lost: {} };

// `view`: from GET .../sheet-view; both null: no sheet is open
function newSheet(experiment, view) {
  return {
    experiment,
    pollTimer: null,
    pollGeneration: 0,
    statusKnown: false, // its status was fetched once
    running: false, // a job of it runs, or is being started
    editedReady: false, // its last job completed: an edited sheet exists
    lastStatus: null, // the last completed status
    // the latest status, whatever its phase: what Reset all takes back (a
    // failed job's status names the decisions too)
    decisionStatus: null,
    reportsShown: {}, // the last status's reports, by entry id
    // the sheet the header was last read for (the view's sha at selection,
    // then each completed job's final); null while a failed re-read waits
    // for its retry
    headerFor: view ? view.sha256 : null,
    // what the last job was started for: one that failed is not started
    // again for the same reason (Read again does)
    readFor: null, // readKey of its inputs
    wroteFor: null, // unwrittenKey of its decisions
    // {timer, what, writes}: the job about to start by itself, "write" or
    // "recompute"; `writes`: decisions wait to be written either way
    due: null,
    // what the last Recompute is compared with once read again, and what
    // it changed (inputs.js marks): {before (roundSnapshot), sent}
    roundSent: null,
    marks: NO_MARKS,
    // the inputs above the first change, when the job started from this
    // page: their reports stay shown while it runs (#215); `job`: the
    // workflow id that start answered with
    kept: NO_KEPT,
  };
}

let sheet = newSheet(null, null);

// the inputs list as last loaded, of any experiment: it can arrive before
// the card switches
let inputsSeen = null; // {entryId, items}

// By entry id, as these outlive a switch to another sheet and back:
const confirming = new Set(); // its Confirm all is on its way
const sendingRound = new Set(); // its round is on its way
const roundFailedFor = new Map(); // -> the round body (JSON) whose send failed

// the state of `experiment` while the card shows it, else null: a response
// for another one must not touch the card
function shown(experiment) {
  return sheet.experiment?.entry_id === experiment.entry_id ? sheet : null;
}

function isConfirming() {
  return confirming.has(sheet.experiment?.entry_id);
}

function isSendingRound() {
  return sendingRound.has(sheet.experiment?.entry_id);
}

function stopPolling() {
  sheet.pollGeneration += 1;
  clearTimeout(sheet.pollTimer);
}

function startPolling() {
  stopPolling();
  later(sheet, sheet.pollGeneration, 0);
}

function later(of, generation, delayMs = POLL_MS) {
  of.pollTimer = setTimeout(() => poll(of, generation), delayMs);
}

function cancelDue() {
  clearTimeout(sheet.due?.timer);
  sheet.due = null;
}

// The job a change starts by itself: a recompute for a round or updates
// no job read (it writes the decisions too), else a write of decisions
// made and not written (a Confirm all whose job did not start: a
// reload). Null for nothing new: a failed job or round is not started
// again for the same reason (Read again does).
function dueJob() {
  if (sheet.running || isSendingRound() || isConfirming()) return null;
  const unwritten = sheet.lastStatus ? unwrittenKey(sheet.lastStatus) : "";
  // a run that left nothing unwritten: the same decision made again later
  // is a new one
  if (!unwritten) sheet.wroteFor = null;
  const writes = Boolean(unwritten) && unwritten !== sheet.wroteFor;
  const items = shownItems();
  const round = roundSize() ? JSON.stringify(roundBody()) : "";
  const last = { read: sheet.readFor, round: roundFailedFor.get(sheet.experiment.entry_id) ?? null };
  if (items && recomputeDue(changesToApply(), readKey(items), round, last)) return { what: "recompute", writes };
  return writes ? { what: "write", writes } : null;
}

// each change waits SETTLE_MS again, so a proposal shows while one is
// still speaking; a change during a job waits for it: its end settles again
function startSoon() {
  cancelDue();
  const due = dueJob();
  if (!due) return;
  const timer = setTimeout(() => {
    sheet.due = null;
    if (sheet.running || isConfirming()) return;
    if (due.what === "write") startJob(sheet.experiment);
    else recompute();
  }, SETTLE_MS);
  sheet.due = { timer, ...due };
}

// leaving the sheet: decisions are written now, a recompute waits until
// it is shown again (its status settles then)
function leaveSheet() {
  stopPolling();
  const writes = sheet.due?.writes;
  cancelDue();
  if (writes) startJob(sheet.experiment);
}

function idle() {
  sheet.running = false;
  applyStatus.textContent = "";
  applyStatus.classList.remove("busy");
  showFinalSheetButtons();
}

function note(text) {
  applyStatus.textContent = text;
  applyStatus.classList.remove("busy");
}

function busy(text) {
  applyStatus.textContent = text;
  applyStatus.classList.add("busy");
}

// the overview folds once the shown sheet has updates
function updateProgress() {
  setOverviewUpdates(shownItems()?.length ?? null);
}

// the round's changes and the updates no job read in these words: what
// Recompute sends and reads
function changesToApply() {
  const items = shownItems();
  return roundSize() + (items ? inputsToRead(items, sheet.reportsShown).length : 0);
}

// Recompute while there are changes, else Confirm all of `status`'s
// ticked edits once every update is read; `jobRunning`: neither now
function showActions(status, jobRunning = false) {
  // the sheet's own confirmation brings the buttons back itself
  if (isConfirming()) return;
  const changes = changesToApply();
  const items = shownItems();
  const transcribing = items && items.some((item) => !item.text);
  recomputeBtn.hidden = changes === 0 && !(transcribing && roundSize());
  recomputeBtn.disabled = jobRunning || Boolean(transcribing);
  recomputeBtn.title = jobRunning ? "The updates are being read"
    : transcribing ? "Wait: a recording is being transcribed" : "";
  recomputeLabelEl.textContent = recomputeLabel(Math.max(changes, roundSize()));
  const all = status ? status.inputs || [] : [];
  const keys = changes ? [] : pendingKeys(all);
  const marked = new Set(checkedKeys(all));
  confirmAllBtn.hidden = keys.length === 0;
  const wait = jobRunning || !status || status.phase !== "completed" ? "The updates are being read"
    : settled(status, items) ? "" : "Wait: the updates are read again";
  confirmAllBtn.disabled = Boolean(wait);
  confirmAllBtn.title = wait;
  confirmAllLabelEl.textContent = confirmAllLabel(keys.length, keys.filter((key) => marked.has(key)).length) + "...";
}

// the experiment's inputs list, null before it arrived
function itemsOf(experiment) {
  return experiment && inputsSeen?.entryId === experiment.entry_id ? inputsSeen.items : null;
}

function shownItems() {
  return itemsOf(sheet.experiment);
}

// Reset all: shown with a decision to take back, used between runs (the
// server refuses while a job reads them)
function showTakeBack(status, jobRunning) {
  resetBtn.hidden = !status || !decisionCount(status);
  resetBtn.disabled = jobRunning;
  resetBtn.title = jobRunning ? "The updates are being read" : "";
}

// what is in the sheet now, a table to glance at: the step once per
// group, then column, value and samples per edit
function renderWritten(rows) {
  writtenBody.replaceChildren();
  writtenTable.hidden = rows.length === 0;
  for (const row of rows) {
    const tr = document.createElement("tr");
    if (row.first) tr.className = "written-first";
    for (const [field, text] of [
      ["step", row.first ? row.step : ""], ["column", row.column], ["old", row.old ?? ""],
      ["value", row.value], ["samples", row.samples],
    ]) {
      const td = document.createElement("td");
      td.className = "written-" + field;
      td.textContent = text;
      tr.append(td);
    }
    writtenBody.append(tr);
  }
}

function renderResult(status) {
  applySummary.textContent = editSummary(status);
  renderWritten(writtenEdits(status));
  applyResult.hidden = false;
}

// `of`: the sheet it was started for; opening another one, or polling anew,
// ends it
async function poll(of, generation) {
  const { experiment } = of;
  let res;
  try {
    res = await fetch(experimentUrl(experiment, "edit-status"));
  } catch {
    if (generation === of.pollGeneration) later(of, generation);
    return;
  }
  if (generation !== of.pollGeneration) return;
  if (!res.ok && res.status !== 404) {
    // a server hiccup: keep asking; anything else (the login ended) is
    // told and polling stops
    if (res.status >= 500) {
      later(of, generation);
      return;
    }
    showError("Could not read the job's status: " + await errorDetail(res));
    if (generation === of.pollGeneration) idle();
    return;
  }
  of.statusKnown = true;
  if (res.status === 404) {
    of.editedReady = false;
    idle();
    of.lastStatus = null;
    of.decisionStatus = null;
    of.reportsShown = {};
    showTakeBack(null, false);
    updateProgress();
    setReports({}, false, true, null, of.marks);
    labJob(experiment, null, false, "");
    showActions(null);
    jobEnded(experiment);
    settle();
    return;
  }
  const status = await res.json().catch(() => null);
  if (generation !== of.pollGeneration) return;
  if (!status) {
    later(of, generation);
    return;
  }
  of.running = status.phase !== "completed" && status.phase !== "failed";
  // while the job runs, the last run's reports stay under the inputs it
  // has not reached yet (its own replace them one by one)
  of.reportsShown = of.running
    ? { ...of.reportsShown, ...reportsByEntry(status) }
    : reportsByEntry(status);
  // while a job runs, the updates it has reported are decided already;
  // the others show the last run's reports
  const { fresh, kept } = freshReports(status, of.running, { kept: of.kept.notes, job: of.kept.job });
  if (!kept.size) of.kept = NO_KEPT;
  if (status.phase === "completed" && of.roundSent) {
    // read again after a Recompute: what the round changed
    of.marks = {
      changed: changedEntries(of.roundSent.before, roundSnapshot(status)),
      lost: lostUnticks(of.roundSent.sent, status),
    };
    of.roundSent = null;
  }
  setReports(of.reportsShown, of.running, true, fresh, of.marks, status.asking ?? null);
  labJob(experiment, of.reportsShown, of.running, status.phase === "failed" ? status.error || "unknown error" : "");
  of.decisionStatus = status;
  // while a job runs, the buttons stay, closed, for the last run's edits
  showActions(of.running ? { ...status, inputs: Object.values(of.reportsShown) } : status, of.running);
  showTakeBack(status, of.running);
  if (status.phase === "completed") {
    of.editedReady = true;
    idle();
    of.lastStatus = status;
    jobEnded(experiment);
    renderResult(status);
    updateProgress();
    // the job wrote a sheet the header has not been read for yet
    if (status.final && status.final !== of.headerFor) refreshSheet(of, status.final);
    settle();
    return;
  }
  if (status.phase === "failed") {
    // the download refuses after a failed job, whatever an earlier one wrote
    of.editedReady = false;
    idle();
    jobEnded(experiment);
    // not started again for these inputs by itself (Read again does)
    of.readFor = failedReadKey(of.readFor, shownItems()) || FAILED_BEFORE_INPUTS;
    showError("Reading the updates failed: " + (status.error || "unknown error"));
    readAgainBtn.hidden = false;
    // an update added while it ran, already listed: recomputed all the same
    startSoon();
    return;
  }
  readAgainBtn.hidden = true;
  busy(describeEditPhase(status));
  showFinalSheetButtons();
  later(of, generation);
}

// after a status settled, or the inputs arrived: what waits, and the
// job that is due
function settle() {
  if (sheet.running || isConfirming()) return;
  const items = shownItems();
  if (items) waitingNote(items);
  startSoon();
}

// the inputs list as just loaded (inputs.js): a new or revised update
// is one more change for Recompute
function inputsLoaded(experiment, items) {
  inputsSeen = { entryId: experiment.entry_id, items };
  if (!shown(experiment)) return;
  updateProgress();
  if (sheet.readFor === FAILED_BEFORE_INPUTS) sheet.readFor = readKey(items);
  // a revised or deleted update holds back the ones after it
  if (!sheet.running) showActions(sheet.lastStatus);
  showFinalSheetButtons();
  if (sheet.statusKnown) settle();
}

// no job starts while an input has no text (the server refuses): the
// card says what it waits for, and when waiting is no use
function waitingNote(items) {
  if (items.some((item) => !item.text && !item.transcribing)) {
    note("A recording has no text: write it or delete it, then the updates are read.");
  } else if (items.some((item) => !item.text)) {
    busy("Waiting for the transcript...");
  } else if (!sheet.running) {
    note("");
  }
}

function post(experiment, path, body) {
  return postJson(experimentUrl(experiment, path), body);
}

// Confirm all's confirmation of every ticked edit, then the job that
// writes them; "" once confirmed, else why not
async function confirmEdits(experiment, keys) {
  // no job may start on a snapshot without these confirmations: settle
  // waits too (startJob or the poll gives the button back), and a write
  // already due goes with this one
  confirming.add(experiment.entry_id);
  if (shown(experiment)) {
    confirmAllBtn.disabled = true;
    cancelDue();
  }
  let why;
  try {
    why = await post(experiment, "edits/confirm", { keys });
  } finally {
    confirming.delete(experiment.entry_id);
  }
  if (why) {
    // the server's view decides what is still pending (another tab may
    // have run a job)
    if (shown(experiment)) startPolling();
    return why;
  }
  decidedHere(experiment);
  // the write was asked for: it starts even if the user moved on
  if (shown(experiment)) confirmAllBtn.hidden = true;
  // every report changes, and the last status predates the confirmations
  startJob(experiment, null);
  return "";
}

// the round, then the job that reads the updates again: once
async function recompute() {
  const { experiment, lastStatus } = sheet;
  if (sheet.running || isSendingRound() || recomputeBtn.disabled) return;
  clearError();
  const round = roundSize() ? roundBody() : null;
  const before = lastStatus ? roundSnapshot(withRound(lastStatus, round)) : null;
  const sent = sentUnticks();
  const decided = roundEntries();
  if (round) {
    // ticks made while it is on its way stay for the next round; the
    // button stays off until then
    sendingRound.add(experiment.entry_id);
    recomputeBtn.disabled = true;
    let why;
    try {
      why = await post(experiment, "edits/round", round);
    } finally {
      sendingRound.delete(experiment.entry_id);
    }
    if (why) {
      roundFailedFor.set(experiment.entry_id, JSON.stringify(round));
      showError("Could not apply the round: " + why);
      if (shown(experiment)) startPolling();
      return;
    }
    roundFailedFor.delete(experiment.entry_id);
    decidedHere(experiment);
    clearSent(round, experiment.entry_id);
  }
  const of = shown(experiment);
  if (of) {
    of.roundSent = { before, sent };
    of.marks = NO_MARKS;
  }
  startJob(experiment, decided);
}

async function confirmAll() {
  const { experiment, lastStatus: status } = sheet;
  if (!status || confirmAllBtn.disabled) return;
  if (!await confirmDialog(confirmQuestion(status), "Confirm all")) return;
  clearError();
  const why = await confirmEdits(experiment, pendingKeys(status.inputs || []));
  if (why) {
    showError("Could not confirm: " + why);
    return;
  }
  const of = shown(experiment);
  if (of) of.marks = NO_MARKS;
  // the updates it covered are locked now
  reloadInputs(experiment);
}

async function resetDecisions() {
  const { experiment, decisionStatus } = sheet;
  const n = decisionStatus ? decisionCount(decisionStatus) : 0;
  const what = n === 1 ? "the 1 decision" : n ? "all " + n + " decisions" : "every decision";
  const question = "Reset " + what + "? The draft goes back to the batch's Excel as it was copied.";
  if (!await confirmDialog(question, "Reset")) return;
  clearError();
  const why = await post(experiment, "edits/reset", {});
  // a refused reset keeps the round not sent yet
  if (why) showError("Could not reset: " + why);
  else {
    clearRound(experiment.entry_id);
    // asked again below, by the list
    dropSheetAnswer(experiment);
  }
  const of = shown(experiment);
  if (of) of.marks = NO_MARKS;
  reloadInputs(experiment);
  if (of) startPolling();
}

// The card for a newly selected experiment with an uploaded sheet
// (`view` from GET .../sheet-view), or none.
export function showEdit(experiment, view) {
  leaveSheet();
  sheet = newSheet(experiment, view);
  roundFor(experiment ? experiment.entry_id : null);
  idle();
  confirmAllBtn.hidden = recomputeBtn.hidden = true;
  showTakeBack(null, false);
  updateProgress();
  showFinalSheet(experiment, Boolean(view));
  readAgainBtn.hidden = true;
  applyResult.hidden = true;
  if (!experiment || !view) {
    // nothing to poll: the tiles forget the last job's reports here
    setReports({}, false, false, null, NO_MARKS);
  }
  // made before sheets, or by the other tool of this page's past: the
  // header says so, nothing to poll
  if (!experiment || !view) return;
  startPolling();
}

// the header follows the sheet the last job left (`final`: its sha);
// a failed read is tried again a poll's interval later, while this
// sheet is shown and nothing has read the header since
async function refreshSheet(of, final) {
  of.headerFor = final;
  let view;
  try {
    view = await fetchSheetView(of.experiment);
  } catch {
    if (of.headerFor !== final) return;
    of.headerFor = null;
    setTimeout(() => {
      if (of === sheet && of.headerFor === null) refreshSheet(of, final);
    }, POLL_MS);
    return;
  }
  // opened again since: its header was read then
  if (!view || of !== sheet) return;
  showSheet(of.experiment, view);
  showOverview(view);
  showLab(of.experiment, view);
}

// the fallback after a failed job: the same inputs, read once more
function readAgain() {
  clearError();
  if (!sheet.experiment) return;
  sheet.readFor = null;
  readAgainBtn.hidden = true;
  startJob(sheet.experiment);
}

// posts the start whatever is shown; the card is touched only while
// it still shows this experiment. `decided`: the inputs whose decisions
// changed (null: all of them)
async function startJob(experiment, decided = new Set()) {
  const of = shown(experiment);
  let kept = null; // this start's
  if (of) {
    // any job reads the new updates and writes the decisions too
    cancelDue();
    const items = shownItems();
    of.running = true;
    if (items) of.readFor = readKey(items);
    of.wroteFor = of.lastStatus ? unwrittenKey(of.lastStatus) : null;
    readAgainBtn.hidden = true;
    applyResult.hidden = true;
    busy("Starting...");
    showFinalSheetButtons();
    confirmAllBtn.hidden = recomputeBtn.hidden = true;
    // the latest status: a failed run's knows only what it reported
    const notes = decided ? unchangedAbove(items, of.decisionStatus || of.lastStatus, decided) : new Set();
    kept = { notes, job: null };
    of.kept = kept;
    // no ticking on the way out: the job reads the decisions
    setReports(of.reportsShown, true, true, notes, of.marks);
  }
  // the kept notes are this start's while no later start replaced them
  const forget = () => {
    if (of && of.kept === kept) of.kept = NO_KEPT;
  };
  try {
    const res = await fetch(experimentUrl(experiment, "edit-async"), { method: "POST" });
    if (!res.ok) {
      // the job running now, if any, is not this page's
      forget();
      // 409: a job runs already (another tab), its progress is shown;
      // 422: an input is not ready (a recording being transcribed): the
      // inputs list with its text starts the job
      if (res.status !== 409 && res.status !== 422) {
        const detail = await errorDetail(res);
        if (shown(experiment)) {
          showError("Could not read the updates: " + detail);
          readAgainBtn.hidden = false;
        }
      }
      // a poll puts the card back as the server sees it (pending edits,
      // confirmations already made)
      if (shown(experiment)) startPolling();
      return;
    }
    const id = await res.json().then((job) => job.job_id, () => null);
    if (kept) kept.job = id;
    // the reservation is written when the POST returns: polled at once
    if (shown(experiment)) startPolling();
  } catch (err) {
    forget();
    if (shown(experiment)) {
      showError("Network error: " + err.message);
      readAgainBtn.hidden = false;
      startPolling();
    }
  }
}

// null when the experiment did not start from a sheet; throws when
// SAND or NOMAD failed to answer
export async function fetchSheetView(experiment) {
  const res = await fetch(experimentUrl(experiment, "sheet-view"));
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(await errorDetail(res));
  return res.json();
}

export function initEdit() {
  initFinalSheet(() => ({
    experiment: sheet.experiment,
    known: sheet.statusKnown,
    running: sheet.running,
    editedReady: sheet.editedReady,
    status: sheet.decisionStatus,
    sendingRound: isSendingRound(),
  }));
  addInputsListener(inputsLoaded);
  readAgainBtn.addEventListener("click", readAgain);
  // the card's experiment, not the selection: they differ while a newly
  // selected experiment's summary is loading
  confirmAllBtn.addEventListener("click", () => {
    if (sheet.experiment) confirmAll();
  });
  recomputeBtn.addEventListener("click", () => {
    if (sheet.experiment) recompute();
  });
  onRoundChange(() => {
    if (sheet.statusKnown && !sheet.running && !isSendingRound()) {
      showActions(sheet.lastStatus);
      startSoon();
    }
  });
  // a round not sent yet lives in this page only
  window.addEventListener("beforeunload", (event) => {
    if (anyRound()) event.preventDefault();
  });
  resetBtn.addEventListener("click", () => {
    if (sheet.experiment) resetDecisions();
  });
}
