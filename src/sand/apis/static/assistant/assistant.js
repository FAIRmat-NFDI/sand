// The assistant during a recording: a request after "hi sand" in the live
// transcript is parsed once, acted on, answered in the lab view's chat.
// The recording runs on. Nothing happens outside a recording.

import { shownPages, showStep } from "../lab.js";
import { onLiveFinal } from "../live-transcript.js";
import { stopSaidIn } from "../voice/commands.js";
import { beep } from "../voice/feedback.js";
import { finished, heard, requested, startLog } from "./assistant-log.js";
import { OUT_OF_SCOPE, answer, feedbackLine, parseRequest, valueFree } from "./assistant-logic.js";
import { requestsIn } from "./wake-logic.js";

const chatEl = document.getElementById("lab-chat");
const KEPT = 8; // turns shown; the older ones go

// a wake word waiting for its request, and the recording it was said in:
// it never carries over to another recording
let pending = false;
let pendingIn = null;
// the log of each running recording, by its live connection
const logs = new Map();
// After a reply, the next utterance may be a request said without the
// wake word (a retry, a follow-up): for this long, in this recording.
const FOLLOW_UP_MS = 15000;
let followUpUntil = 0;
let followUpIn = null;

// record.js: a recording starts (its live connection, the step label)
export function startAssistantLog(recording, stepLabel) {
  if (recording) logs.set(recording, startLog(stepLabel, performance.now()));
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

function say(words, reply) {
  const turn = document.createElement("li");
  turn.className = "lab-chat-turn";
  const you = document.createElement("span");
  you.className = "lab-chat-you";
  you.textContent = words;
  const sand = document.createElement("span");
  sand.className = "lab-chat-sand";
  sand.textContent = reply;
  turn.append(you, sand);
  chatEl.append(turn);
  while (chatEl.children.length > KEPT) chatEl.firstChild.remove();
  chatEl.scrollTop = chatEl.scrollHeight;
}

// the reply to one request, after doing what it asks
function act(words) {
  const { pages, index } = shownPages();
  const request = parseRequest(words, pages, index);
  if (request.kind === "action") {
    let position;
    if (request.action === "step") position = request.step;
    else if (request.action === "next" || request.action === "previous") {
      const page = pages[index + (request.action === "next" ? 1 : -1)];
      if (!page) return { request, reply: request.action === "next" ? "This is the last step." : "This is the first step.", ok: false };
      position = page.position;
    } else return { request, reply: OUT_OF_SCOPE, ok: false }; // notes are the recording's own commands
    if (!showStep(position)) return { request, reply: answer({ query: "step", step: position }, pages).text, ok: false };
    return { request, reply: feedbackLine({ ...request, step: position }), ok: true };
  }
  if (request.kind === "query") return { request, reply: answer(request, pages).text, ok: true };
  return { request, reply: OUT_OF_SCOPE, ok: false };
}

function onPiece(piece, recording) {
  if (recording !== pendingIn) pending = false;
  pendingIn = recording;
  // the lab view's assistant: in the full view the user clicks
  if (!document.body.classList.contains("lab-mode")) {
    pending = false;
    return;
  }
  const log = logs.get(recording);
  const now = performance.now();
  if (log) heard(log, piece, now, pending);
  const found = requestsIn(piece, pending);
  const wasPending = pending;
  pending = found.pending;
  const inWindow = recording === followUpIn && now < followUpUntil;
  const plain = !found.requests.length && !wasPending && !found.pending && !stopSaidIn(piece);
  if (plain && inWindow) followUp(piece, log, now);
  for (const { words, sure } of found.requests) {
    const { request, reply, ok } = act(words);
    // "hey Sam, pass me the pipette": a colleague's name and no request
    // in the words is talk to people, not to sand
    const silent = !sure && request.kind === "unknown";
    if (log) requested(log, now, { words, sure, request, reply, taken: !silent, why: silent ? "unsure wake word, no request" : "" });
    if (silent) continue;
    reply_(recording, now, words, reply, ok);
  }
}

// an utterance without a wake word, right after a reply: taken only when
// the grammar understands all of it and it carries no value
function followUp(piece, log, now) {
  const { pages, index } = shownPages();
  const request = parseRequest(piece, pages, index);
  const taken = valueFree(request, pages);
  if (!taken) {
    const why = request.kind === "unknown" ? "follow-up window: no request" : "follow-up window: not a plain request";
    if (log) requested(log, now, { words: piece, sure: false, request, reply: null, taken: false, why });
    return;
  }
  const { reply, ok } = act(piece);
  if (log) requested(log, now, { words: piece, sure: false, request, reply, taken: true, why: "follow-up window" });
  reply_(followUpIn, now, piece, reply, ok);
}

function reply_(recording, now, words, reply, ok) {
  say(words, reply);
  beep(ok ? "ok" : "error");
  followUpIn = recording;
  followUpUntil = now + FOLLOW_UP_MS;
}

export function initAssistant() {
  onLiveFinal(onPiece);
}
