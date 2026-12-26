// What the assistant does with the pieces of the live transcript: which
// words go to the reader (the language model, assistant/reader.js), and
// when its reading is acted on. Pure: the host asks the reader, acts
// and replies (assistant.js); a test can record instead.
//
// Words are read when sand is called ("hi sand"), when a greeting may
// have been the call misheard ("hi son"), and in the window after a
// reply (a retry without the call). The transcriber cuts speech at
// every short pause, so the pieces that follow are joined to the words
// and read again, until a silence ends the request: none for a command
// ("go to step 5" is done when its reading comes), SETTLE_MS after a
// question (it may go on: "what is the material name" | "in step 9"),
// HOLD_MS after words that stop in the middle of a request.

import { stopSaidIn } from "../voice/commands.js";
import { called } from "./wake-logic.js";

// after a reply: the next piece may be a request without the wake word
export const FOLLOW_UP_MS = 15000;
export const HOLD_MS = 4000;
export const SETTLE_MS = 1500;
// a request is settled with what there is after this, pieces or not
export const MAX_HOLD_MS = 10000;

export function newState() {
  return { pending: false, open: null, followUpUntil: 0, reads: 0 };
}

// The open request: {words, sure (sand's name was heard), named (a name
// sand's is taken for was heard), at: the first piece's time, last: when
// words were last heard, pieces: the times of its pieces, read: the
// number of its last reading asked, reading: that reading once it came}.
//
// host.read(words, sure, read): ask the reader; its answer comes back
//   through decideReading with the same `read`.
// host.take(open, requests, why): act on the requests and reply.
// host.skip(open, why): only log.

function open(state, words, { sure, named }, now, host) {
  state.open = { words, sure, named, at: now, last: now, pieces: [now], read: 0, reading: null };
  ask(state, host);
}

function ask(state, host) {
  const o = state.open;
  o.read = ++state.reads;
  o.reading = null;
  host.read(o.words, o.sure, o.read);
}

const unknown = (requests) => requests.every((r) => r.kind === "unknown");

// When the open request is settled if nothing more is heard; Infinity
// while its reading is awaited (the reader has its own time limit).
export function dueAt(state) {
  const o = state.open;
  if (!o || !o.reading) return Infinity;
  if (o.reading.failed) return o.last;
  const { complete, requests } = o.reading;
  // only a question waits: it may go on
  const wait = !complete ? HOLD_MS : requests.some((r) => r.kind === "query") ? SETTLE_MS : 0;
  return Math.min(o.at + MAX_HOLD_MS, o.last + wait);
}

// The open request ends here: acted on, answered, or dropped.
// superseded: the user called sand again before it was settled.
function settle(state, now, host, superseded = false) {
  const o = state.open;
  state.open = null;
  const reading = o.reading;
  const reply = (requests, why) => {
    host.take(o, requests, why);
    state.followUpUntil = now + FOLLOW_UP_MS;
  };
  if (!reading) return host.skip(o, superseded ? "called again before it was read" : "not read");
  if (reading.failed) return o.sure && !superseded ? reply([{ kind: "failed" }], "the reader failed") : host.skip(o, "the reader failed");
  if (!reading.complete && (!reading.requests.length || unknown(reading.requests))) {
    // "hi sand, what is the" and nothing more
    if (o.sure && !superseded) return reply([{ kind: "unfinished" }], "the rest never came");
    return host.skip(o, superseded ? "called again before its rest came" : "the rest never came");
  }
  if (!reading.for_sand || !reading.requests.length || unknown(reading.requests)) {
    // "hey Sam, pass me the pipette": talk to people; said to sand by
    // its own name, it gets the sorry line
    if (o.sure && !superseded) return reply([{ kind: "unknown" }], "no request sand knows");
    return host.skip(o, reading.for_sand ? "no request sand knows" : "not said to sand");
  }
  return reply(reading.requests, superseded ? "called again" : o.pieces.length > 1 ? "joined over a pause" : "read");
}

function advance(state, now, host) {
  if (state.open && now >= dueAt(state)) settle(state, now, host);
}

// the reader's answer to host.read: {for_sand, complete, requests}, or
// {failed: true}. One for words that have changed since is dropped.
export function decideReading(state, read, reading, now, host) {
  const o = state.open;
  if (!o || o.read !== read) return;
  o.reading = reading;
  advance(state, now, host);
}

// the host's timer, at dueAt
export function decideTime(state, now, host) {
  advance(state, now, host);
}

// The user is speaking (the host sees the open utterance grow): the
// silence has not begun.
export function decideSpeaking(state, now) {
  if (state.open) state.open.last = now;
}

export function decidePiece(state, piece, now, host) {
  if (stopSaidIn(piece)) return;
  const call = called(piece, state.pending);
  state.pending = call.pending;
  // sand's name: a new request, whatever was open
  if (call.named) {
    if (state.open) settle(state, now, host, true);
    if (call.words) open(state, call.words, call, now, host);
    return;
  }
  // the timer should have fired: a late piece is not its rest
  if (state.open) advance(state, now, host);
  if (state.open && now >= state.open.at + MAX_HOLD_MS) settle(state, now, host);
  if (state.open) {
    const o = state.open;
    o.words = `${o.words} ${piece.trim()}`;
    o.last = now;
    o.pieces.push(now);
    ask(state, host);
    return;
  }
  // a retry without the call, or a call misheard: the reader says
  // whether it was for sand at all
  if (call.words) open(state, call.words, call, now, host);
  else if (now < state.followUpUntil && piece.trim()) open(state, piece.trim(), { sure: false, named: false }, now, host);
}

// The page a step action asks for: its index, or -1 when the sheet has
// none (a step that is not there, next at the last, an action that is
// not about steps).
export function pageAsked(request, pages, index) {
  if (request.action === "step") return pages.findIndex((p) => p.position === request.step);
  if (request.action === "next") return index + 1 < pages.length ? index + 1 : -1;
  if (request.action === "previous") return index > 0 ? index - 1 : -1;
  return -1;
}
