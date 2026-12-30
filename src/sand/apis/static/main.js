// Entry point: log in, wire each card, and route the experiment
// selection to the cards that depend on it.

import { initAuth, login } from "./api.js";
import { fetchSheetView, initEdit, showEdit } from "./edit-mode.js";
import {
  initExperiments, loadExperiments, onExperimentSelected, showSheet,
} from "./experiments.js";
import { initFeedback, showFeedback } from "./feedback.js";
import { leaveSend } from "./final-sheet.js";
import { initInputs, showInputs } from "./inputs.js";
import { initLab, showLab } from "./lab.js";
import { clearLiveTranscript, initLiveToggle } from "./live-transcript.js";
import { initNotes } from "./notes.js";
import { initOverview, showOverview } from "./overview.js";
import { initRecord, recoverRecordings } from "./record.js";
import { showError } from "./ui.js";
import { initAssistant } from "./assistant/assistant.js";
import { initSpeech } from "./voice/speech.js";
import { initVoiceMode } from "./voice/voice-mode.js";

function showLoginPrompt(problem = "") {
  const problemEl = document.getElementById("login-problem");
  problemEl.textContent = problem;
  problemEl.style.display = problem ? "block" : "none";
  document.getElementById("login-prompt").style.display = "block";
  document.getElementById("app-content").style.display = "none";
  document.getElementById("auth-area").innerHTML = "";
}

// NOMAD manages the login: no logout here
function showApp(userName) {
  document.getElementById("login-prompt").style.display = "none";
  document.getElementById("app-content").style.display = "block";

  const nameEl = document.createElement("span");
  nameEl.textContent = userName;
  document.getElementById("auth-area").replaceChildren(nameEl);

  loadExperiments().catch((err) => {
    showError("Could not load your drafts: " + err.message);
  });
  recoverRecordings();
}

const SESSION_WARNINGS = {
  expiring: "Your NOMAD login is about to end: NOMAD is not renewing it. "
    + "Keep NOMAD open in this browser while you use SAND.",
  lost: "Your NOMAD login has ended: SAND can't load or save anything until you log in to NOMAD again. "
    + "This page picks the new login up by itself; then try again what failed.",
};

// The app stays visible: a recording may be running, a note half typed.
function showSession(state) {
  const el = document.getElementById("session-warning");
  if (state === "ok") {
    el.style.display = "none";
    return;
  }
  const link = document.createElement("a");
  link.href = "#";
  link.textContent = "Open NOMAD";
  link.addEventListener("click", (event) => {
    event.preventDefault();
    login();
  });
  el.replaceChildren(document.createTextNode(SESSION_WARNINGS[state] + " "), link);
  el.style.display = "block";
}

initFeedback();
initExperiments();
initRecord();
initNotes();
initInputs();
initEdit();
initOverview();
initLab();
initLiveToggle();
initVoiceMode();
initAssistant();
initSpeech();

// The header and the Sheet card need the sheet view; a stale answer
// (the selection changed meanwhile) is dropped.
let selectionGeneration = 0;
const workspace = document.getElementById("workspace");
// A sheet uploaded this recently may still be in NOMAD's processing, so
// "no sheet" (404) is read again until the sheet shows up or the sheet
// is no longer fresh.
const FRESH_MS = 2 * 60 * 1000;
const RETRY_MS = 2000;

function isFresh(experiment) {
  const created = new Date(experiment.created || 0).getTime();
  return Date.now() - created < FRESH_MS;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

onExperimentSelected(async (experiment) => {
  const generation = ++selectionGeneration;
  leaveSend();
  workspace.hidden = !experiment;
  showFeedback(experiment);
  showInputs(experiment);
  clearLiveTranscript();
  if (!experiment) {
    showSheet(null, null);
    showOverview(null);
    showLab(null, null);
    showEdit(null, null);
    return;
  }
  showSheet(experiment); // the name now, the rest when the view is read
  showOverview(null);
  showLab(experiment);
  let view;
  try {
    view = await fetchSheetView(experiment);
    while (view === null && isFresh(experiment) && generation === selectionGeneration) {
      await sleep(RETRY_MS);
      view = await fetchSheetView(experiment);
    }
  } catch (err) {
    if (generation !== selectionGeneration) return;
    showError("Could not read the draft's Excel: " + err.message);
    showSheet(experiment); // unknown whether there is a sheet: no claim
    showLab(experiment);
    showEdit(null, null);
    return;
  }
  if (generation !== selectionGeneration) return;
  showSheet(experiment, view);
  showOverview(view);
  showLab(experiment, view);
  showEdit(experiment, view);
});

document.getElementById("login-btn").addEventListener("click", login);

initAuth({ onLogin: showApp, onLogout: showLoginPrompt, onSession: showSession }).catch((err) => {
  console.error("Auth init failed:", err);
  showLoginPrompt("Could not reach SAND: " + err.message);
});
