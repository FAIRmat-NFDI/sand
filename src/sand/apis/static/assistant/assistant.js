// The assistant during a recording: words said to sand in the live
// transcript are read by the reader (a language model), acted on, and
// answered in the lab view's chat. The recording runs on. Nothing
// happens outside a recording, or when sand has no reader. The deciding
// is decide-logic.js; this file does what it decides.

import { chatReply, chatThinking, shownPages, showStep } from "../lab.js";
import { pageAsked, stepOf } from "../lab-logic.js";
import { onLiveFinal, onLiveText } from "../live-transcript.js";
import { beep } from "../voice/feedback.js";
import { speakReply, speechChosen, stopSpeech } from "../voice/speech.js";
import { finished, heard, requested, startLog } from "./assistant-log.js";
import { FAILED, UNFINISHED, answer, checkRequest, feedbackLine, repeatLine, sorryLine, stopLine, toSpeak } from "./assistant-logic.js";
import { callWaits, decidePiece, decideReading, decideSpeaking, decideTime, dueAt, newState } from "./decide-logic.js";
import { readWords } from "./reader.js";

let available = false;
// the state of the conversation, in one recording: it never carries
// over to another
let state = newState();
let stateIn = null;
let timer = null;
let spoken = ""; // the open utterance, as last seen
let lastAnswer = ""; // the answer last given, for "repeat"
// the log of each running recording, by its live connection
const logs = new Map();

// record.js: a recording starts (its live connection, the step label).
// The conversation starts new with it.
export function startAssistantLog(recording, stepLabel) {
  reset();
  stopSpeech();
  lastAnswer = ""; // kept across a look at the full view, not across recordings
  stateIn = recording;
  if (recording) logs.set(recording, startLog(stepLabel, performance.now()));
}

// record.js: the recording stops, before its last text is waited for.
// Words still open are logged as such, not acted on; no reply after
// this, spoken or not.
export function endAssistant(recording) {
  if (recording !== stateIn) return;
  stopSpeech();
  const log = logs.get(recording);
  if (state.open && log) {
    const { parts, sure } = state.open;
    const words = parts.map((p) => p.text).join(" ");
    requested(log, performance.now(), { words, sure, request: null, reply: null, taken: false, why: "open, the recording ended", pieces: parts });
  }
  reset();
  stateIn = null;
}

// record.js: the log so far, for the browser's storage while the
// recording runs; null while nothing was heard
export function snapshotAssistantLog(recording) {
  return finished(logs.get(recording));
}

// record.js: the recording is uploaded; what to send, or null
export function takeAssistantLog(recording) {
  const log = logs.get(recording);
  logs.delete(recording);
  return finished(log);
}

// record.js: the recording is discarded, its log with it
export function dropAssistantLog(recording) {
  logs.delete(recording);
}

// The reply to one request, after doing what it asks. The reader's
// request is checked against the sheet first (checkRequest).
function act(raw) {
  const { pages, index } = shownPages();
  const request = checkRequest(raw, pages, index);
  if (request.kind === "action" && request.action === "repeat") return { request, ...repeatLine(lastAnswer) };
  if (request.kind === "action") {
    const asked = pageAsked(request, pages, index);
    if (asked < 0) return { request, reply: stopLine(request, pages, index), ok: false };
    const position = pages[asked].position;
    showStep(position);
    return { request, reply: feedbackLine({ ...request, step: stepOf(pages[asked]) }), ok: true };
  }
  if (request.kind === "query") return { request, reply: answer(request, pages), ok: true };
  if (request.kind === "unfinished") return { request, reply: UNFINISHED, ok: false };
  if (request.kind === "failed") return { request, reply: FAILED, ok: false };
  return { request, reply: sorryLine(request), ok: false };
}

function host(recording) {
  const log = logs.get(recording);
  return {
    read(words, sure, read, before) {
      const { pages, index } = shownPages();
      chatThinking(recording, true);
      readWords(words, sure, before, pages, index).then((reading) => {
        chatThinking(recording, false);
        if (recording !== stateIn) return;
        if (!inLabView()) return reset();
        decideReading(state, read, reading, performance.now(), host(recording));
        arm(recording);
      });
    },
    take(said, requests, why) {
      // one after the other: a step shown is the step the next is about
      const done = requests.map(act);
      const now = performance.now();
      for (const { request, reply } of done) {
        // taken: said to sand, to be marked so in the note
        if (log) requested(log, now, { words: said.words, sure: said.sure, request, reply, taken: said.marked, why, pieces: said.pieces });
      }
      chatReply(said.words, done.map((d) => d.reply).join(" "));
      const spoken = toSpeak(done);
      const answered = toSpeak(done.filter((d) => d.ok));
      if (answered) lastAnswer = answered;
      // a spoken answer says itself that the question was understood;
      // a refused request still gets its tone
      const refused = done.some((d) => !d.ok);
      if (refused) beep("error");
      if (spoken && speechChosen()) speakReply(spoken).then((said) => said || refused || beep("ok"));
      else if (!refused) beep("ok");
    },
    skip(said, why) {
      if (log) requested(log, performance.now(), { words: said.words, sure: said.sure, request: null, reply: null, taken: false, why, pieces: said.pieces });
    },
  };
}

function reset() {
  // the readings keep counting: one still on its way is of no new request
  state = { ...newState(), reads: state.reads };
  clearTimeout(timer);
  timer = null;
}

const inLabView = () => document.body.classList.contains("lab-mode");

// the open request is settled when nothing more is heard
function arm(recording) {
  clearTimeout(timer);
  timer = null;
  const due = dueAt(state);
  if (due === Infinity) return;
  timer = setTimeout(() => {
    timer = null;
    if (recording !== stateIn) return;
    if (!inLabView()) return reset();
    decideTime(state, performance.now(), host(recording));
    arm(recording);
  }, Math.max(0, due - performance.now()));
}

function onPiece(piece, recording) {
  // a recording that has stopped, or an older one
  if (!available || recording !== stateIn) return;
  // the lab view's assistant: in the full view the user clicks
  if (!inLabView()) {
    reset();
    return;
  }
  const log = logs.get(recording);
  const now = performance.now();
  if (log) heard(log, piece, now, Boolean(callWaits(state, now)));
  decidePiece(state, piece, now, host(recording));
  arm(recording);
}

// A piece only comes when its utterance ends. While it is being spoken
// the open utterance grows: the open request's silence has not begun.
function onText(text, open, recording) {
  const grew = open && open !== spoken;
  spoken = open;
  if (recording !== stateIn || !state.open || !grew) return;
  decideSpeaking(state, performance.now());
  arm(recording);
}

export async function initAssistant() {
  onLiveFinal(onPiece);
  onLiveText(onText);
  try {
    available = Boolean((await (await fetch("ui-config")).json()).assistant_available);
  } catch {
    // no reader: the pieces are the note, nothing more
  }
}
