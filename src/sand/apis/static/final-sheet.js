// The final sheet: download it, send it to NOMAD, and why not yet. The
// server says why, with the inputs list; this card asks again when a job
// ended or something was decided. It knows the job only by `jobNow`.

import { errorDetail, experimentUrl } from "./api.js";
import {
  batchToSend, downloadFilename, sendBlock, sendQuestion, sentTexts, sheetAnswerOld, sheetBlock,
} from "./edit-logic.js";
import { markSent, nextBatch, requireExperiment } from "./experiments.js";
import { onSheetAnswer, reloadInputs, setInputsReadOnly } from "./inputs.js";
import { holdRecordings, recordingBusy } from "./record.js";
import { onRoundChange, roundSize } from "./round.js";
import { clearError, confirmDialog, showError } from "./ui.js";
import { voiceModeOff } from "./voice/voice-mode.js";

const downloadFinalBtn = document.getElementById("download-final-btn");
const downloadOriginalBtn = document.getElementById("download-original-btn");
const sendBtn = document.getElementById("send-btn");
const sendLabel = document.getElementById("send-label");
const sentLink = document.getElementById("sent-link");
const sentLinkLabel = document.getElementById("sent-link-label");
const sentNote = document.getElementById("sent-note");
const sendNote = document.getElementById("send-note");
const header = document.getElementById("sheet-header");
// what a sent sheet can't do any more: record, note, apply. Not the
// unsent recordings' list: a recording must still be saved as a file
const sentLocked = [
  ".section-record .record-header", ".section-record .record-main",
  ".section-record .record-footer", ".section-note", ".section-apply",
].map((selector) => document.querySelector(selector));

// the Edits card as it is now (initFinalSheet): {experiment: the one it
// shows, known: its status was read, running, editedReady: its last job
// completed, status: the latest, sendingRound: ticks are on their way}
let jobNow;
let downloading = false;
const sending = new Set(); // entry ids of the sheets on their way to NOMAD
// entry id -> {sent: where this page sent the sheet, seq}: a "not sent"
// read asked before the send ended must not hide it; one asked after
// says the batch upload was deleted since
const sentHere = new Map();
let sendsEnded = 0; // `seq` of the latest send that ended here
let sentFor = null; // entry id of the sheet whose sent state is loaded
let isSent = false; // that sheet is in NOMAD: it can't change any more
// another sheet was picked and is loading: the card still shows the last
// one, its send button and link must not stand under the new name
let sendLeft = false;
// why the final sheet cannot be had, as the server said with the inputs
// list: {entryId, block, at}, null while it is asked (`sheetAnswerOld`)
let sheetAnswer = null;
let sheetAskedFor; // the status (updated_at) it was asked again for
let sheetDecided = false; // a decision was made here since: ask once no job runs

function stillShown(experiment) {
  return jobNow().experiment?.entry_id === experiment.entry_id;
}

// the shown experiment's answer about its final sheet, null while asked
function answerShown() {
  const answered = sheetAnswer && sheetAnswer.entryId === jobNow().experiment?.entry_id;
  return answered && !sheetDecided ? sheetAnswer : null;
}

// the inputs list as it arrived, also while an editor holds its render
function sheetAnswered(experiment, data) {
  sheetAnswer = { entryId: experiment.entry_id, block: data.sheet_block, at: data.status_at };
  if (!stillShown(experiment)) return;
  askSheetAgain(experiment);
  showFinalSheetButtons();
}

// between jobs: a running one closes the buttons, and its end asks
function askSheetAgain(experiment) {
  const { running, known, status } = jobNow();
  if (running || !known) return;
  const answer = answerShown();
  const at = status ? status.updated_at : null;
  // without an answer the list is on its way
  if (!sheetDecided && (!answer || !sheetAnswerOld(answer, at, sheetAskedFor))) return;
  sheetAskedFor = at;
  sheetDecided = false;
  sheetAnswer = null;
  reloadInputs(experiment);
}

// the sheet to download is the last run's, once every edit is decided
// and written into it: not while a job runs
export function showFinalSheetButtons() {
  const { experiment, running, known, editedReady } = jobNow();
  const block = sheetBlock({ running, answer: answerShown() });
  downloadFinalBtn.disabled = !editedReady || Boolean(block) || downloading;
  downloadFinalBtn.title = block
    || (editedReady ? "" : "No edited Excel yet: the updates have not been read");
  // the original is there whatever the job does
  downloadOriginalBtn.disabled = downloading;
  const why = sendWhyNot();
  const onItsWay = Boolean(experiment) && sending.has(experiment.entry_id);
  sendBtn.hidden = isSent;
  sendBtn.disabled = !known || !experiment || sentFor !== experiment.entry_id
    || Boolean(why) || onItsWay;
  sendBtn.title = why
    || "A new batch in NOMAD, read from this draft's Excel. After that the draft can't be changed";
  sendLabel.textContent = onItsWay ? "Sending..." : "Send as a new batch";
  // step 3 says why not yet; the sent note above the cards says the rest
  sendNote.textContent = why || "Puts your edited Excel into a new upload in NOMAD. After that, this draft can't be changed.";
  sendNote.hidden = isSent;
}

function sendShown(experiment) {
  return !sendLeft && stillShown(experiment);
}

export function leaveSend() {
  sendLeft = true;
  sentFor = null;
  showSent(null);
  showFinalSheetButtons();
}

function sendWhyNot() {
  const { running, sendingRound } = jobNow();
  return sendBlock({ running, answer: answerShown(), round: roundSize() > 0 || sendingRound });
}

// A sent sheet is done: its batch is in NOMAD, and a change is a new
// sheet from that batch.
function showSent(sent) {
  isSent = Boolean(sent);
  header.classList.toggle("is-sent", isSent);
  sentLink.hidden = !sent;
  sentNote.hidden = !sent;
  if (sent) {
    const texts = sentTexts(sent);
    sentLink.href = sent.upload_url;
    sentLinkLabel.textContent = texts.link;
    sentNote.textContent = texts.note;
  }
  for (const el of sentLocked) {
    el.inert = isSent;
    el.classList.toggle("sent-locked", isSent);
  }
  // its buttons are locked now: a voice command would still record
  if (isSent) voiceModeOff();
  setInputsReadOnly(isSent);
}

// where the experiment's sheet was sent, once per selection
async function loadSent(experiment) {
  const id = experiment.entry_id;
  sentFor = null;
  showSent(sentHere.get(id)?.sent || null);
  showFinalSheetButtons();
  const asked = sendsEnded;
  try {
    const res = await fetch(experimentUrl(experiment, "sent"));
    // the body is read first: the sheet shown can change meanwhile
    const body = res.ok ? await res.json() : await errorDetail(res);
    if (!sendShown(experiment)) return;
    if (!res.ok) {
      showError("Could not read where the draft was sent: " + body);
      return;
    }
    if (!body && sentHere.get(id)?.seq <= asked) sentHere.delete(id);
    const sent = sentHere.get(id)?.sent || body;
    markSent(id, sent);
    showSent(sent);
    sentFor = id;
  } catch (err) {
    if (sendShown(experiment)) showError("Network error: " + err.message);
  }
  showFinalSheetButtons();
}

async function sendSheet() {
  clearError();
  const experiment = requireExperiment();
  if (!experiment) return;
  const waitForRecording = "Wait until the recording is saved, then send.";
  if (recordingBusy()) {
    showError(waitForRecording);
    return;
  }
  const batch = batchToSend(nextBatch(experiment), jobNow().status);
  const ok = await confirmDialog(sendQuestion(batch), "Send");
  // by entry id: a rename replaces the sheet's object
  if (!ok || !sendShown(experiment)) return;
  const id = experiment.entry_id;
  // the dialog was open meanwhile: an edit ticked since is not in the sheet
  const why = sending.has(id) ? "It is on its way" : sendWhyNot();
  if (why) {
    showError("Not sent: " + why);
    return;
  }
  // a recording may have started while the dialog was open (voice mode)
  if (recordingBusy()) {
    showError(waitForRecording);
    return;
  }
  sending.add(id);
  holdRecordings(id, true);
  showFinalSheetButtons();
  try {
    const res = await fetch(experimentUrl(experiment, "send"), { method: "POST" });
    const body = res.ok ? await res.json() : await errorDetail(res);
    if (res.ok) {
      sentHere.set(id, { sent: body, seq: ++sendsEnded });
      markSent(id, body);
    }
    if (!sendShown(experiment)) return;
    if (!res.ok) {
      showError("Sending failed: " + body);
      // refused for what is in NOMAD: maybe sent from another tab since
      if (res.status === 409) loadSent(experiment);
      return;
    }
    showSent(body);
  } catch (err) {
    if (sendShown(experiment)) showError("Network error: " + err.message);
  } finally {
    sending.delete(id);
    holdRecordings(id, false);
    showFinalSheetButtons();
  }
}

// a decision the server took, with a job to follow: its last answer
// about the sheet is old, also when that job does not start
export function decidedHere(experiment) {
  if (!stillShown(experiment)) return;
  sheetDecided = true;
  showFinalSheetButtons();
}

// Everything was taken back and the inputs list is asked for anew: no
// answer until it is here.
export function dropSheetAnswer(experiment) {
  if (stillShown(experiment)) sheetAnswer = null;
}

// A job ended, or there is none.
export function jobEnded(experiment) {
  askSheetAgain(experiment);
  showFinalSheetButtons();
}

// The Edits card shows another experiment, or none.
export function showFinalSheet(experiment, hasSheet) {
  sheetAskedFor = undefined;
  sheetDecided = false;
  // the last sheet's link must not stay under another's name
  sendLeft = false;
  sentFor = null;
  showSent(null);
  showFinalSheetButtons();
  if (experiment && hasSheet) loadSent(experiment);
}

// `path` is the sheet's endpoint; the server names the file, `suffix`
// completes the experiment's name when it does not
async function downloadSheet(path, suffix) {
  clearError();
  const experiment = requireExperiment();
  if (!experiment) return;
  downloading = true;
  showFinalSheetButtons();
  try {
    const res = await fetch(experimentUrl(experiment, path));
    if (!res.ok) {
      showError("Download failed: " + await errorDetail(res));
      return;
    }
    const url = URL.createObjectURL(await res.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = downloadFilename(
      res.headers.get("Content-Disposition"), experiment.name + suffix);
    link.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    showError("Network error: " + err.message);
  } finally {
    // the button follows the gate of whatever the card shows now
    downloading = false;
    showFinalSheetButtons();
  }
}

export function initFinalSheet(jobNowFn) {
  jobNow = jobNowFn;
  onSheetAnswer(sheetAnswered);
  onRoundChange(showFinalSheetButtons); // a round not applied holds the send
  downloadFinalBtn.addEventListener("click", () => downloadSheet("final-sheet", ".xlsx"));
  downloadOriginalBtn.addEventListener("click", () => downloadSheet("original-sheet", " (original).xlsx"));
  sendBtn.addEventListener("click", sendSheet);
}
