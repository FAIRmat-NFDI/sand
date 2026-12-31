// The Record card: recording (with live transcript), discard, uploading
// an audio file, and keeping a recording whose upload failed. While a
// recording runs it is written to the browser's storage every few
// seconds (recording-store.js), so a reload, a crash or an empty
// battery loses seconds, not the session: what is left is offered on
// the next load, in the unsent list.

import { currentUserId, experimentUrl, loginRefused, sessionState } from "./api.js";
import { dropAssistantLog, endAssistant, snapshotAssistantLog, startAssistantLog, takeAssistantLog } from "./assistant/assistant.js";
import { lockExperimentSelect, requireExperiment } from "./experiments.js";
import { reportNewInput } from "./inputs.js";
import { labChatDiscarded, labChatSaved, labChatStarted, labChatStopped, labChatTranscribed, labStepLabel } from "./lab.js";
import { recordingStepText } from "./lab-logic.js";
import {
  clearLivePanel,
  clearLiveTranscript,
  liveTextSoFar,
  sendLiveChunk,
  startLiveTranscript,
  stopLiveTranscript,
  storeLiveChosen,
} from "./live-transcript.js";
import { appendChunks, chunksOf, deleteRecording, keepStorage, listRecordings, putRecording, updateRecording } from "./recording-store.js";
import { copies, copyText, FLUSH_MS, recoveredProblem, stillToSend, toRecover } from "./recording-store-logic.js";
import { clearEntryLink, clearError, confirmDialog, showError } from "./ui.js";

const recordBtn = document.getElementById("record-btn");
const discardBtn = document.getElementById("discard-btn");
const uploadBtn = document.getElementById("upload-btn");
const uploadInput = document.getElementById("upload-input");
const statusEl = document.getElementById("status");
const recordingStepEl = document.getElementById("recording-step");
const labelInput = document.getElementById("record-label");
const audioEntryEl = document.getElementById("audio-entry");
const unsentEl = document.getElementById("unsent-recordings");
const copiesEl = document.getElementById("local-copies");
const copiesListEl = document.getElementById("local-copies-list");
const sectionEl = recordBtn.closest(".section-record");

// Keep in sync with MAX_UPLOAD_BYTES in apis/shared/http.py.
const MAX_UPLOAD_SIZE = 25 * 1024 * 1024;

let mediaRecorder = null;
let chunks = [];
let timerInterval = null;
let startTime = 0;
// The experiment chosen when recording started: the upload must go
// there even if the dropdown changes while recording.
let recordingExperiment = null;
// Recordings whose upload failed, and the ones found in the browser's
// storage on login: kept until uploaded or discarded. `storeId` names
// the stored copy, which stays as a local copy once the recording is
// saved (KEPT_DAYS from the upload) and goes when it is discarded;
// `persisted`: the copy holds the whole recording (the page may be
// left without losing it).
let unsent = [];
const UNSENT_CHECK_MS = 5000;
// Uploads run one after another: each owns the buttons and the status line.
let uploadQueue = Promise.resolve();
let pendingUploads = 0;
// Stopped recordings that still wait for their transcript before uploading.
let finalizing = 0;

function formatTime(ms) {
  const seconds = Math.floor(ms / 1000);
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

function startTimer() {
  startTime = Date.now();
  timerInterval = setInterval(() => {
    statusEl.textContent = "Recording " + formatTime(Date.now() - startTime);
  }, 200);
}

function stopTimer() {
  clearInterval(timerInterval);
  timerInterval = null;
}

// Resolves to "started", or to why not: "busy", "no-sheet", "login",
// "mic" or "cancelled". Shows the error itself, except for "busy" and
// "cancelled". stillWanted is asked once the microphone is open: the
// caller may no longer want the recording then.
export async function startRecording(stillWanted = () => true) {
  // the record button is disabled then; a voice command is not
  if (isRecording() || pendingUploads > 0) return "busy";
  clearError();
  const experiment = requireExperiment();
  if (!experiment) return "no-sheet";
  if (heldFor(experiment)) return "held";
  // with the sheet, before any await: another sheet may be shown by the
  // time the microphone opens. The step at the start, not at the stop:
  // Next may be clicked while recording.
  const stepLabel = labStepLabel();
  // a recording lives only in memory until uploaded: do not start one
  // that cannot be saved
  if (sessionState() !== "ok") {
    showError("Log in to NOMAD again before you record: the recording could not be saved.");
    return "login";
  }
  let stream;
  try {
    // echo cancellation (the browsers' default, named here on purpose):
    // sand's spoken replies, played by the page, are taken out of the
    // microphone
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true } });
  } catch (err) {
    showError("Microphone access denied. Check your browser permissions.");
    return "mic";
  }
  // another start may have passed the check above while this one waited
  // for the microphone
  if (isRecording() || pendingUploads > 0) {
    stream.getTracks().forEach((t) => t.stop());
    return "busy";
  }
  if (!stillWanted()) {
    stream.getTracks().forEach((t) => t.stop());
    return "cancelled";
  }
  // a send may have started while the microphone opened
  if (heldFor(experiment)) {
    stream.getTracks().forEach((t) => t.stop());
    return "held";
  }

  recordingExperiment = experiment;
  lockExperimentSelect(true);
  chunks = [];
  const myChunks = chunks; // this recording's: a new one rebinds `chunks`
  const recorder = new MediaRecorder(stream);
  mediaRecorder = recorder;
  // what became of this recording, known only after the upload
  recorder.stepLabel = stepLabel;
  recorder.outcome = new Promise((resolve) => {
    recorder.resolveOutcome = resolve;
  });

  // the copy in the browser's storage: the chunks since the last flush
  // are appended, the record rewritten with the text and the log so far
  const startedAt = new Date().toISOString();
  const stored = {
    id: startedAt + "-" + Math.random().toString(36).slice(2, 8),
    owner: currentUserId(),
    startedAt,
    lastWriteAt: startedAt,
    experiment: { upload_id: experiment.upload_id, entry_id: experiment.entry_id, name: experiment.name },
    label: stepLabel || labelInput.value.trim(),
    mimeType: "",
    state: "running",
    transcript: "",
    storeLive: storeLiveChosen(),
    assistant: null,
  };
  // the writes one after the other, so a late flush never follows the
  // delete of a discarded recording or the stop's own flush
  let writing = Promise.resolve();
  let closed = false; // discarded or empty: no more writes
  let flushed = 0; // chunks written so far
  const flush = (patch = {}) => {
    const from = flushed;
    const fresh = myChunks.slice(from);
    flushed = myChunks.length;
    Object.assign(stored, {
      lastWriteAt: new Date().toISOString(),
      mimeType: recorder.mimeType,
      label: recorder.stepLabel || labelInput.value.trim(),
      transcript: liveTextSoFar(myConn),
      storeLive: storeLiveChosen(),
      assistant: snapshotAssistantLog(myConn),
    }, patch);
    const record = { ...stored };
    // → whether the copy now holds everything up to this flush
    writing = writing.then(async () => {
      if (closed) return false;
      // the chunks not written are written next time: the stored audio
      // stays a whole from its start, never with a gap
      if (fresh.length && (await appendChunks(stored.id, from, fresh)) === null) {
        flushed = Math.min(flushed, from);
        return false;
      }
      return (await putRecording(record)) !== null && flushed === myChunks.length;
    });
    return writing;
  };
  const forget = () => {
    closed = true;
    writing = writing.then(() => deleteRecording(stored.id));
  };

  recorder.ondataavailable = (e) => {
    if (e.data.size > 0) {
      chunks.push(e.data);
      sendLiveChunk(myConn, e.data);
    }
  };

  recorder.onstop = async () => {
    clearInterval(flushTimer);
    endAssistant(myConn);
    labChatStopped(myConn);
    if (recorder.discardRequested) {
      // close this recording's relay without flushing: nothing is saved,
      // and it gives up the panel, so no late finals repaint it
      stopLiveTranscript(myConn, true);
      dropAssistantLog(myConn);
      labChatDiscarded(myConn);
      forget();
      stream.getTracks().forEach((t) => t.stop());
      if (mediaRecorder === recorder) {
        // only reset shared state if no newer recording took over
        lockExperimentSelect(false);
        recordingExperiment = null;
        chunks = [];
        clearLivePanel();
        statusEl.textContent = "Recording discarded.";
        uploadBtn.disabled = false;
      }
      recorder.resolveOutcome("discarded");
      return;
    }
    // snapshot this recording's state BEFORE any await: the record
    // button is live again during the relay wait, and a new recording
    // rebinds the globals (chunks, mediaRecorder, recordingExperiment)
    const experiment = recordingExperiment;
    recordingExperiment = null;
    const recorded = chunks;
    const mimeType = recorder.mimeType;
    stream.getTracks().forEach((t) => t.stop());
    lockExperimentSelect(false);
    // fires after the final ondataavailable, so the last chunk has been
    // streamed before we tell the relay to flush; the promise resolves
    // with the full final transcript once the relay closed
    // the toggle state at stop time decides whether the live text is
    // stored; either way the panel keeps showing it
    const storeLive = storeLiveChosen();
    const label = recorder.stepLabel || labelInput.value.trim();
    statusEl.textContent = "Finishing transcript...";
    finalizing += 1;
    renderUnsent();
    let liveTranscript;
    try {
      liveTranscript = await stopLiveTranscript(myConn);
    } finally {
      finalizing -= 1;
      renderUnsent();
    }
    labChatTranscribed(myConn, liveTranscript);
    // nothing reaches the log once the stop began: taken here, with the rest
    const assistant = takeAssistantLog(myConn);
    const blob = new Blob(recorded, { type: mimeType });
    if (blob.size === 0) {
      forget();
      showError("No audio recorded.");
      statusEl.textContent = "";
      uploadBtn.disabled = false;
      recorder.resolveOutcome("empty");
      return;
    }
    // the whole of it stored before the upload: a failed upload, a
    // closed tab, and it is still offered on the next login
    const persisted = await flush({ state: "stopped", transcript: liveTranscript, storeLive, label, assistant });
    const item = {
      blob,
      experiment,
      transcript: storeLive ? liveTranscript : "",
      label,
      assistant,
      time: new Date(startedAt),
      conn: myConn, // the chat's bubbles of it
      storeId: stored.id,
      owner: stored.owner,
      persisted,
    };
    let outcome = "unsent";
    try {
      outcome = await uploadRecording(item);
    } catch (err) {
      // not expected: the recording is kept, and whoever waits for the
      // outcome gets one
      console.error(err);
      if (!unsent.includes(item)) unsent.push(item);
      item.problem = "The upload failed.";
      renderUnsent();
    } finally {
      recorder.resolveOutcome(outcome);
    }
  };

  const myConn = startLiveTranscript();
  startAssistantLog(myConn, stepLabel);
  labChatStarted(myConn, experiment.entry_id, stepLabel);
  flush();
  const flushTimer = setInterval(flush, FLUSH_MS);
  // timeslice: periodic chunks feed the live stream; the local blob is
  // assembled from the same chunks, so the stored audio is unchanged
  recorder.start(250);
  discardBtn.hidden = false;
  recordBtn.innerHTML = '<span class="material-icons">stop</span> Stop';
  recordBtn.classList.remove("btn-primary");
  recordBtn.classList.add("btn-recording");
  uploadBtn.disabled = true;
  sectionEl.classList.add("is-recording"); // the lab view's indicator
  recordingStepEl.textContent = recordingStepText(stepLabel);
  // without a step the line matters only in the lab view
  recordingStepEl.classList.toggle("lab-only", !stepLabel);
  recordingStepEl.hidden = false;
  startTimer();
  return "started";
}

// Returns a promise of what became of the recording: "saved", "unsent"
// (kept for a retry), "discarded" or "empty". null when none was running.
export function stopRecording() {
  let outcome = null;
  if (mediaRecorder && mediaRecorder.state === "recording") {
    outcome = mediaRecorder.outcome;
    mediaRecorder.stop();
  } else {
    stopLiveTranscript();
  }
  discardBtn.hidden = true;
  sectionEl.classList.remove("is-recording");
  recordingStepEl.hidden = true;
  stopTimer();
  recordBtn.innerHTML = '<span class="material-icons">mic</span> Record';
  recordBtn.classList.remove("btn-recording");
  recordBtn.classList.add("btn-primary");
  return outcome;
}

function audioExtension(blob) {
  const mimeSubtype = blob.type ? blob.type.split(";")[0].split("/")[1] : null;
  return mimeSubtype || "wav";
}

// Resolves to "saved", "login" (NOMAD did not accept the login) or
// "failed". Shows the error itself, except for "login".
// `saved.entryId` gets the new entry's id when it is saved
async function uploadAudio(blobOrFile, experiment, transcript, label, assistant = null, saved = {}) {
  if (!experiment) return "failed";
  pendingUploads += 1;
  renderUnsent();
  const previous = uploadQueue;
  let finished;
  uploadQueue = new Promise((resolve) => {
    finished = resolve;
  });
  await previous;
  try {
    return await sendAudio(blobOrFile, experiment, transcript, label, assistant, saved);
  } finally {
    pendingUploads -= 1;
    if (pendingUploads === 0) {
      recordBtn.disabled = false;
      uploadBtn.disabled = false;
      statusEl.textContent = "";
    }
    renderUnsent();
    finished();
  }
}

async function sendAudio(blobOrFile, experiment, transcript, label, assistant, saved = {}) {
  recordBtn.disabled = true;
  uploadBtn.disabled = true;
  statusEl.textContent = "Uploading audio to NOMAD...";
  clearError();
  clearEntryLink(audioEntryEl);

  const form = new FormData();
  if (blobOrFile instanceof File) {
    form.append("file", blobOrFile);
  } else {
    form.append("file", blobOrFile, "recording." + audioExtension(blobOrFile));
  }
  // the live transcription result: the entry is created pre-transcribed
  // and the automatic whisper run is skipped
  if (transcript) form.append("transcript", transcript);
  if (label) form.append("label", label);
  // the assistant's log of the recording: stored as an event next to it
  if (assistant) form.append("assistant", JSON.stringify(assistant));

  try {
    const res = await fetch(experimentUrl(experiment, "audio"), { method: "POST", body: form });
    if (res.status === 401) {
      loginRefused();
      return "login";
    }
    if (res.ok) saved.entryId = (await res.clone().json().catch(() => ({}))).entry_id || null;
    const stored = await reportNewInput(
      audioEntryEl,
      res,
      "Audio upload failed",
      "Audio added to " + experiment.name + ".",
      "View audio entry on NOMAD"
    );
    // a label typed meanwhile for the next recording is kept
    if (stored && labelInput.value.trim() === label) labelInput.value = "";
    return stored ? "saved" : "failed";
  } catch (err) {
    showError("Network error: " + err.message);
    return "failed";
  }
}

// --- recordings whose upload failed ------------------------------------

// Resolves to "saved" or "unsent". A recording found in the storage
// may be listed in another tab too: it is sent under a lock on its id,
// held until its copy is marked sent, so the other tab's Retry finds
// it locked or sent and never sends it a second time.
async function uploadRecording(item) {
  if (!item.storeId || item.conn) return send(item);
  const locks = navigator.locks;
  if (!locks) return send(item); // no locks (an old browser): the check in send alone
  return locks.request("sand-recording-" + item.storeId, { ifAvailable: true }, async (lock) => {
    if (lock) return send(item);
    showError("This recording is being sent from another tab.");
    return "unsent";
  });
}

async function send(item) {
  // found in the storage on login: another tab may have sent it since
  if (item.storeId && !item.conn) {
    const records = await listRecordings();
    if (records && !stillToSend(records, item.storeId)) {
      unsent = unsent.filter((other) => other !== item);
      renderUnsent();
      showError("This recording was sent or discarded from another tab.");
      return "unsent";
    }
  }
  const saved = {};
  const result = await uploadAudio(item.blob, item.experiment, item.transcript, item.label, item.assistant, saved);
  if (result === "saved") {
    if (item.conn && saved.entryId) labChatSaved(item.conn, saved.entryId);
    unsent = unsent.filter((other) => other !== item);
    if (item.storeId) {
      await updateRecording(item.storeId, { state: "sent", sentAt: new Date().toISOString(), entryId: saved.entryId || "" });
      renderCopies();
    }
  } else {
    if (!unsent.includes(item)) {
      unsent.push(item);
      // the label went with this recording, not with the next one
      if (labelInput.value.trim() === item.label) labelInput.value = "";
    }
    // Retried by itself once the login is back. Not when the token looks
    // valid and NOMAD still refuses it: that would retry without end.
    item.waitsForLogin = result === "login" && sessionState() !== "ok";
    if (item.waitsForLogin) {
      item.problem = "Waiting for your NOMAD login: it uploads by itself once you are logged in.";
    } else if (result === "login") {
      item.problem = "NOMAD did not accept your login. Log in to NOMAD again, then retry.";
    } else {
      item.problem = "The upload failed.";
    }
    // a wait for the login is this page's; the copy says why it waits
    if (item.storeId) updateRecording(item.storeId, { state: "unsent", problem: item.waitsForLogin ? "" : item.problem });
  }
  renderUnsent();
  return result === "saved" ? "saved" : "unsent";
}

// This user's sent recordings kept on the device: listed under "Local
// copies" with Save as file and Delete; the ones older than KEPT_DAYS
// are removed.
async function renderCopies() {
  const owner = currentUserId();
  const records = await listRecordings();
  if (!records || owner !== currentUserId()) return;
  const { kept, expired } = copies(records.filter((r) => r.owner === owner), Date.now());
  for (const record of expired) deleteRecording(record.id);
  copiesEl.hidden = kept.length === 0;
  copiesListEl.replaceChildren(...kept.map((record) => {
    const text = document.createElement("p");
    text.textContent = copyText(record);
    const row = document.createElement("div");
    row.className = "local-copy";
    row.append(
      text,
      unsentButton("Save as file", "btn-outlined", async () => {
        const parts = await chunksOf(record.id);
        if (parts?.length) saveUnsentAsFile({ blob: new Blob(parts, { type: record.mimeType }), time: new Date(record.startedAt) });
      }),
      unsentButton("Delete", "btn-outlined", async () => {
        if (!await confirmDialog("Delete this local copy? The recording stays in NOMAD.", "Delete")) return;
        await deleteRecording(record.id);
        renderCopies();
      }),
    );
    return row;
  }));
}

// main.js, at login: the recordings the browser's storage still holds
// for this user: cut short (the page ended while recording) or never
// sent. Offered in the unsent list, to send into their own draft, save
// as a file, or discard. Another user's recordings, listed before, go
// from the list; their copies stay for them.
export async function recoverRecordings() {
  const owner = currentUserId();
  unsent = unsent.filter((item) => !item.storeId || item.owner === owner);
  const records = await listRecordings();
  if (!records || owner !== currentUserId()) return;
  const { items, again } = toRecover(records, Date.now(), owner);
  if (again) setTimeout(recoverRecordings, again);
  for (const item of items) {
    const { record } = item;
    if (unsent.some((other) => other.storeId === record.id)) continue;
    const parts = await chunksOf(record.id);
    if (!parts || !parts.length) {
      // ended before a chunk was written: nothing to offer
      deleteRecording(record.id);
      continue;
    }
    unsent.push({
      blob: new Blob(parts, { type: record.mimeType }),
      experiment: record.experiment,
      // cut short: the text stops before the audio does, so the audio is
      // transcribed anew once sent, as a recording without a live text
      transcript: !item.cutShort && record.storeLive ? record.transcript : "",
      label: record.label,
      assistant: record.assistant,
      time: new Date(record.startedAt),
      conn: null,
      storeId: record.id,
      owner,
      persisted: true,
      problem: recoveredProblem(item),
    });
  }
  renderUnsent();
  renderCopies();
}

export function isRecording() {
  return Boolean(mediaRecorder) && mediaRecorder.state === "recording";
}

// A retry waits for a recording to finish: an upload takes over the record
// button and the status line.
function busy() {
  return isRecording() || finalizing > 0 || pendingUploads > 0;
}

// a recording not saved yet: the sheet must not be sent before it
export function recordingBusy() {
  return busy();
}

// entry ids of the sheets being sent: no recording starts for them, it
// could not be saved once the sheet is sent
const held = new Set();

export function holdRecordings(entryId, on) {
  if (on) held.add(entryId);
  else held.delete(entryId);
}

function heldFor(experiment) {
  if (!held.has(experiment.entry_id)) return false;
  showError("The draft is being sent to NOMAD: no new recording for it.");
  return true;
}

function retryUnsent(item) {
  clearError();
  if (isRecording()) {
    showError("Stop the recording before you retry.");
    return;
  }
  if (busy()) return;
  uploadRecording(item);
}

function saveUnsentAsFile(item) {
  const stamp = item.time.toISOString().slice(0, 16).replace(/[T:]/g, "-");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(item.blob);
  link.download = "sand_recording_" + stamp + "." + audioExtension(item.blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function discardUnsent(item) {
  // no automatic retry behind the open dialog: it would upload a
  // recording the user is about to discard
  const waited = item.waitsForLogin;
  item.waitsForLogin = false;
  if (!await confirmDialog("Discard this recording? It was not uploaded.", "Discard")) {
    item.waitsForLogin = waited;
    return;
  }
  unsent = unsent.filter((other) => other !== item);
  if (item.storeId) deleteRecording(item.storeId);
  renderUnsent();
}

function unsentButton(text, className, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn btn-small " + className;
  button.textContent = text;
  button.disabled = finalizing > 0 || pendingUploads > 0;
  button.addEventListener("click", onClick);
  return button;
}

function renderUnsent() {
  unsentEl.replaceChildren(...unsent.map((item) => {
    const time = item.time.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const text = document.createElement("p");
    text.textContent = "Not uploaded: recording of " + time
      + (item.label ? ' ("' + item.label + '")' : "")
      + " for " + item.experiment.name + ". " + item.problem;

    const actions = document.createElement("div");
    actions.className = "controls";
    actions.append(
      unsentButton("Retry", "btn-primary", () => retryUnsent(item)),
      unsentButton("Save as file", "btn-outlined", () => saveUnsentAsFile(item)),
      unsentButton("Discard", "btn-outlined", () => discardUnsent(item)),
    );

    const row = document.createElement("div");
    row.className = "unsent-recording";
    row.append(text, actions);
    return row;
  }));
}

async function uploadAudioFile() {
  const file = uploadInput.files[0];
  uploadInput.value = "";
  if (!file) return;

  clearError();
  const experiment = requireExperiment();
  if (!experiment) return;
  if (file.size > MAX_UPLOAD_SIZE) {
    showError("File too large (max 25 MB).");
    return;
  }
  // the panel would look like this file's transcript
  clearLiveTranscript();
  // not kept for a retry: the file is still on the user's disk
  const result = await uploadAudio(file, experiment, "", labelInput.value.trim());
  if (result === "login") showError("Log in to NOMAD again, then upload the file again.");
}

export function initRecord() {
  recordBtn.addEventListener("click", () => {
    if (mediaRecorder && mediaRecorder.state === "recording") {
      stopRecording();
    } else {
      startRecording();
    }
  });

  discardBtn.addEventListener("click", async () => {
    const recorder = mediaRecorder;
    if (!recorder || recorder.state !== "recording") return;
    // the recording keeps running while the dialog is open
    if (!await confirmDialog("Discard this recording? Nothing will be saved.", "Discard")) return;
    if (mediaRecorder !== recorder || recorder.state !== "recording") return;
    // intent rides on THIS recorder object: a quick discard-then-redo
    // creates a new recorder and cannot re-route or reset it
    recorder.discardRequested = true;
    stopRecording();
  });

  uploadBtn.addEventListener("click", () => uploadInput.click());
  uploadInput.addEventListener("change", uploadAudioFile);

  keepStorage();

  setInterval(() => {
    if (busy() || sessionState() !== "ok") return;
    const item = unsent.find((other) => other.waitsForLogin);
    if (item) uploadRecording(item);
  }, UNSENT_CHECK_MS);

  window.addEventListener("beforeunload", (event) => {
    // the browser asks before leaving: a recording whose copy is not
    // whole (no storage, a full disk) would be lost
    if (unsent.some((item) => !item.persisted)) event.preventDefault();
  });

  // not in beforeunload: the user may choose to stay, and the recording
  // has to go on then
  window.addEventListener("pagehide", () => {
    if (isRecording()) mediaRecorder.stream.getTracks().forEach((t) => t.stop());
  });
}
