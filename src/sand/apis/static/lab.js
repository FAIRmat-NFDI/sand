// The lab view: the page reduced for work at the glove box. On the left
// one step of the sheet with every column of it in view, on the right
// the Record card: whether it records, and a chat of what was said, your
// words on the right, sand's replies on the left. The rest of the page
// is hidden (styles.css, body.lab-mode). The user picks the step before
// the hands go in.

import { selectedExperiment } from "./experiments.js";
import { addInputsListener } from "./inputs.js";
import { chatItems, markRequest, pieceParts, wordsAfterPieces } from "./lab-chat-logic.js";
import { gotText, labNotes, labPages, notesOfStep, pageAsked, pageIndex, rowLayout, sheetHeaders, sheetTerms, stepStrip } from "./lab-logic.js";
import { clearLiveTranscript, onLiveFinal, onLiveText, setLiveTerms } from "./live-transcript.js";
import { editLineParts, valueParts } from "./value-marks-logic.js";

const enterBtn = document.getElementById("lab-btn");
const exitBtn = document.getElementById("lab-exit-btn");
const sheetEl = document.getElementById("lab-sheet");
const titleEl = document.getElementById("lab-step-title");
const subEl = document.getElementById("lab-step-sub");
const rowsEl = document.getElementById("lab-step-rows");
const unfilledEl = document.getElementById("lab-step-unfilled");
const chipsEl = document.getElementById("lab-step-chips");
const prevBtn = document.getElementById("lab-prev-btn");
const nextBtn = document.getElementById("lab-next-btn");
const stripEl = document.getElementById("lab-strip");
const chatEl = document.getElementById("lab-chat");

let pages = [];
let index = 0;
let shownSheet = null; // entry id of the sheet the pages are of
let withText = new Set(); // ids of the notes with their text, at the last load
let inputs = []; // the sheet's notes, at the last load
let headers = []; // the sheet's column names: the 2 of "solvent 2" is no value
// this session's recordings, oldest first (lab-chat-logic.js), by their
// live connection; the words being spoken; whether the chat follows
// its end (not while the user scrolled up to read)
let recordings = [];
let interim = "";
// the edit job as edit-mode.js last polled it: its reports by note id,
// whether it runs, the last run's error
let job = { reports: {}, running: false, error: "" };
let follow = true;
let chatHeight = 0; // of the last render: a scroll with another height is the browser's, not the user's
const KEPT_RECORDINGS = 20;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setLab(on) {
  // read now: the sheet may have been renamed since its view was shown
  const sheet = selectedExperiment();
  if (on && sheet) sheetEl.textContent = sheet.name || sheet.upload_id;
  document.body.classList.toggle("lab-mode", on);
  if (on) {
    window.scrollTo(0, 0);
    fit(); // the panel had no size while hidden
  }
}

const MANY_UNFILLED = 8; // more empty columns than this are named smaller
const SHRINK = 0.85; // a row too long for its width: this much smaller at most, then its value wraps

// The rows' font from the room a row gets, so that every column of the
// step is in view without scrolling; then a little smaller until no
// name or value is cut, and a value still too long (a note) wraps.
function fit() {
  const style = rowsEl.style;
  const per = Number(style.getPropertyValue("--per")) || 1;
  const cols = Number(style.getPropertyValue("--cols")) || 1;
  const most = (cols === 1 ? 0.023 : 0.0165) * window.innerWidth;
  const roomy = Math.max(11, Math.min(most, (rowsEl.clientHeight / per) * 0.56));
  let size = roomy;
  rowsEl.classList.remove("lab-rows-wrap");
  style.setProperty("--row-font", size + "px");
  // measured as text: half a pixel too much already shows as "…"
  const range = document.createRange();
  const cut = () => [...rowsEl.querySelectorAll(".lab-row-name, .lab-row-value")].some((part) => {
    range.selectNodeContents(part);
    return range.getBoundingClientRect().width > part.getBoundingClientRect().width;
  });
  while (size - 1 >= roomy * SHRINK && cut()) {
    size -= 1;
    style.setProperty("--row-font", size + "px");
  }
  if (cut()) rowsEl.classList.add("lab-rows-wrap");
}

function noteTime(datetime) {
  const parsed = new Date(datetime || "");
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// The chat's words with their numbers shown, so a glance tells whether
// they were heard right: a value with its unit strong, the number of a step,
// a sample or a column soft. Found anew at every render, never stored.
function coloured(parts) {
  return parts.map((part) => (part.kind ? el("span", "lab-" + part.kind, part.text) : part.text));
}

function withValues(text) {
  return coloured(valueParts(text, headers));
}

function bubble(item) {
  const li = el("li", "lab-bubble lab-bubble-" + item.kind);
  const text = el("span", "lab-bubble-text");
  if (item.kind === "piece") {
    for (const part of pieceParts(item)) {
      if (part.said) {
        const said = el("span", "lab-said");
        said.append(...withValues(part.text));
        text.append("\u00ab", said, "\u00bb");
      } else text.append(...withValues(part.text));
    }
  } else if (item.kind === "note" || item.kind === "typing") text.append(...withValues(item.text));
  else if (item.kind === "thinking") text.append(el("span", "lab-dot"), el("span", "lab-dot"), el("span", "lab-dot"));
  else if (item.kind === "proposals") {
    if (!item.lines.length) text.append(el("span", "lab-line lab-line-none", "Nothing to change."));
    for (const line of item.lines) {
      const span = el("span", "lab-line lab-line-" + line.kind);
      span.append(...coloured(line.kind === "edit" ? editLineParts(line.text, headers) : valueParts(line.text, headers)));
      text.append(span);
    }
    if (item.edited) text.append(el("span", "lab-line lab-line-edited", "from the edited note"));
  } else if (item.kind === "reply") text.append(...withValues(item.text));
  else text.textContent = item.kind === "pending" ? "transcribing\u2026" : item.text;
  li.append(text);
  if (item.time) li.append(el("span", "lab-bubble-time", noteTime(item.time)));
  return li;
}

function renderChat() {
  const label = pages[index]?.label || "";
  const notes = labNotes(notesOfStep(inputs, label));
  const draft = selectedExperiment()?.entry_id;
  // a recording whose transcription failed holds every run back (the
  // full view says so under the updates): no dots, the reason instead
  const blocked = inputs.some((item) => !item.text && !item.transcribing);
  const stuck = job.error || (blocked ? "a recording has no text; write it or delete it in the full view" : "");
  chatEl.replaceChildren(...chatItems(notes, recordings, draft, label, interim, { ...job, error: stuck }).map(bubble));
  if (follow) chatEl.scrollTop = chatEl.scrollHeight;
  chatHeight = chatEl.scrollHeight;
}

function recordingOf(conn) {
  return recordings.find((r) => r.conn === conn);
}

// record.js: a recording starts in this draft (its entry id), with the
// label of its step ("" in the full view)
export function labChatStarted(conn, draft, label) {
  recordings.push({ conn, draft, label, startedAt: new Date().toISOString(), running: true, whole: false, entryId: null, thinking: 0, entries: [] });
  recordings = recordings.slice(-KEPT_RECORDINGS);
  interim = "";
  follow = true;
  renderChat();
}

// record.js: the recording stopped; its pieces stay with its step
export function labChatStopped(conn) {
  const recording = recordingOf(conn);
  if (recording) recording.running = false;
  interim = "";
  renderChat();
}

// record.js: the stopped recording's whole live transcript is here ("":
// there is none). The words made final after the stop become its last
// piece; if the pieces cannot be made whole, the stored note is shown.
export function labChatTranscribed(conn, transcript) {
  const recording = recordingOf(conn);
  if (!recording) return;
  const rest = wordsAfterPieces(recording.entries, transcript);
  recording.whole = rest !== null;
  if (rest) recording.entries.push({ kind: "piece", text: rest, marks: [] });
  renderChat();
}

// record.js: discarded, its words with it
export function labChatDiscarded(conn) {
  recordings = recordings.filter((r) => r.conn !== conn);
  interim = "";
  renderChat();
}

// record.js: stored as this note; the chat keeps its pieces where the note is
export function labChatSaved(conn, entryId) {
  const recording = recordingOf(conn);
  if (recording) recording.entryId = entryId;
  renderChat();
}

// assistant.js: sand asked its reader (on), or got the answer (off):
// the chat shows "…" meanwhile
export function chatThinking(conn, on) {
  const recording = recordingOf(conn);
  if (!recording) return;
  recording.thinking = Math.max(0, recording.thinking + (on ? 1 : -1));
  renderChat();
}

// assistant.js: sand's reply to the words it took from the last piece(s)
export function chatReply(words, reply) {
  const recording = recordings.find((r) => r.running) || recordings[recordings.length - 1];
  if (!recording) return;
  markRequest(recording.entries, words);
  recording.entries.push({ kind: "reply", text: reply, words });
  renderChat();
}

function onPiece(piece, conn) {
  const recording = recordingOf(conn);
  if (!recording || !recording.running) return;
  recording.entries.push({ kind: "piece", text: piece.trim(), marks: [] });
  interim = "";
  renderChat();
}

// the utterance still open: it becomes a piece bubble when it ends
function onText(text, open, conn) {
  const recording = recordingOf(conn);
  if (!recording || !recording.running) return;
  const was = interim;
  interim = open;
  if (interim !== was) renderChat();
}

// A note that got its text is no longer the full view's live text: it
// would be shown twice. Only a note of the shown step counts.
function showNotes(experiment, items) {
  inputs = items;
  renderChat();
  const got = notesOfStep(gotText(items, withText), pages[index]?.label || "");
  withText = new Set(items.filter((item) => item.text).map((item) => item.entry_id));
  if (got.length && document.body.classList.contains("lab-mode")) clearLiveTranscript();
}

function render() {
  const page = pages[index];
  if (!page) return;
  titleEl.textContent = page.title;
  subEl.textContent = page.sub.join(" · ");
  const layout = rowLayout(page.rows.length);
  rowsEl.style.setProperty("--cols", layout.cols);
  rowsEl.style.setProperty("--per", layout.per);
  rowsEl.replaceChildren(...page.rows.map((row) => {
    const item = el("div", "lab-row");
    item.append(el("span", "lab-row-name", row.name), el("span", "lab-row-value", row.value));
    return item;
  }));
  rowsEl.hidden = page.rows.length === 0;
  unfilledEl.hidden = page.unfilled.length === 0;
  unfilledEl.style.setProperty("--chip-font", (page.unfilled.length > MANY_UNFILLED ? 0.95 : 1.2) + "vw");
  chipsEl.replaceChildren(...page.unfilled.map((name) => el("span", "lab-chip", name)));
  // the arrows move among the steps, as "previous step" does: the
  // Experiment Info is reached by its strip button
  prevBtn.disabled = pageAsked({ action: "previous" }, pages, index) < 0;
  nextBtn.disabled = pageAsked({ action: "next" }, pages, index) < 0;
  renderStrip();
  follow = true;
  renderChat();
  fit();
}

// edit-mode.js, at every poll of the edit job: its reports by note id
// (the last run's where this one has not reached), whether it runs, the
// last run's error ("" for none). Null reports: no job ever ran.
export function labJob(experiment, reports, running, error) {
  if (experiment.entry_id !== shownSheet) return;
  job = { reports: reports || {}, running, error: error || "" };
  renderChat();
}

// The shown step as the sheet labels it ("2: Spin Coating"), "" outside
// the lab view. A recording made here gets it as its label: what is
// said is about this step.
export function labStepLabel() {
  if (!document.body.classList.contains("lab-mode")) return "";
  return pages[index]?.label || "";
}

// rebuilt on every render: focus that was in the strip moves to the shown step
function renderStrip() {
  const focused = stripEl.contains(document.activeElement);
  stripEl.replaceChildren(...stepStrip(pages, index).map((step, i) => {
    const btn = el("button", "lab-strip-step");
    btn.type = "button";
    btn.title = step.number ? "Step " + step.number + ": " + step.name : "Experiment Info";
    btn.setAttribute("aria-label", btn.title); // read as "Step 1: Spin Coating", not "1Spin Coating"
    if (step.current) btn.setAttribute("aria-current", "step");
    if (step.number) btn.append(el("span", "lab-strip-num", step.number));
    btn.append(el("span", "lab-strip-name", step.name));
    btn.addEventListener("click", () => show(i));
    return btn;
  }));
  if (focused) stripEl.querySelector("[aria-current]")?.focus();
}

function show(i) {
  const before = index;
  index = Math.min(Math.max(i, 0), pages.length - 1);
  // what a stopped recording left is of the step before
  if (index !== before) clearLiveTranscript();
  render();
}

// the pages of the shown sheet and which is shown: the assistant answers from them
export function shownPages() {
  return { pages, index };
}

// true when the sheet has that step
export function showStep(position) {
  const i = pages.findIndex((p) => p.position === position);
  if (i < 0) return false;
  show(i);
  return true;
}

function go(delta) {
  show(index + delta);
}

// The shown sheet's steps (the sheet view), or none: without a sheet
// there is no lab view. A refresh of the same sheet keeps the step.
export function showLab(experiment, view) {
  enterBtn.hidden = !view;
  if (!experiment || !view) {
    if (!experiment || view === null) setLab(false); // not while the view is read
    // another draft or no sheet: the last sheet's words are not its words
    if (!experiment || view === null || experiment.entry_id !== shownSheet) {
      setLiveTerms([]);
      headers = [];
    }
    return;
  }
  const position = shownSheet === experiment.entry_id ? pages[index]?.position : 0;
  // another sheet: its job's reports come with its first poll
  if (shownSheet !== experiment.entry_id) job = { reports: {}, running: false, error: "" };
  shownSheet = experiment.entry_id;
  pages = labPages(view);
  setLiveTerms(sheetTerms(view));
  headers = sheetHeaders(view);
  index = pageIndex(pages, position);
  render();
}

export function initLab() {
  enterBtn.addEventListener("click", () => setLab(true));
  exitBtn.addEventListener("click", () => setLab(false));
  prevBtn.addEventListener("click", () => go(-1));
  nextBtn.addEventListener("click", () => go(1));
  addInputsListener(showNotes);
  onLiveFinal(onPiece);
  onLiveText(onText);
  // scrolled up to read: the chat stays; back at the end: it follows again
  chatEl.addEventListener("scroll", () => {
    if (chatEl.scrollHeight !== chatHeight) return;
    follow = chatEl.scrollHeight - chatEl.scrollTop - chatEl.clientHeight < 40;
  });
  window.addEventListener("resize", fit);
  document.fonts?.ready.then(fit); // the page's font is wider than the fallback
}
