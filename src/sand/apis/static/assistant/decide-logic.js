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

// of the request answered before, sent along with words said after it
const ANSWERED_CHARS = 400;

// after "hi sand" and nothing more: the next piece is its request only
// this long. Said a minute before, it would make a request of dictation.
export const CALL_MS = 15000;

// sand was called and its request has not come yet: "sure", "unsure"
// (how its name was heard), or false
export const callWaits = (state, now) => (now < state.pendingUntil ? state.pending : false);

export function newState() {
  return { pending: false, pendingUntil: 0, open: null, followUpUntil: 0, answered: "", reads: 0 };
}

// The open request: {words, sure (sand's name was heard), named (a name
// sand's is taken for was heard), after (the request answered just
// before, when these words came without a call), at: the first piece's time, last: when
// words were last heard, pieces: the times of its pieces, read: the
// number of its last reading asked, reading: that reading once it came,
// queue: pieces heard while the first reading is awaited, before: the
// words, pieces, reading and last as they were before the last pieces
// were joined, note: the words also hold a change for the note}.
//
// host.read(words, sure, read, before): ask the reader; `before` is
//   the request answered just before, for words said without a call in
//   the window after it ("in step nine" alone says nothing); its answer
//   comes back through decideReading with the same `read`.
// host.take(open, requests, why): act on the requests and reply;
//   open.words are then the request's own, as the reader cut them, and
//   are not to be marked in the note when open.note.
// host.skip(open, why): only log.

function open(state, words, { sure, named }, now, host) {
  const after = !named && now < state.followUpUntil ? state.answered : "";
  state.open = { words, sure, named, after, at: now, last: now, pieces: [now], read: 0, reading: null, queue: [], before: null, note: false };
  ask(state, host);
}

function ask(state, host) {
  const o = state.open;
  o.read = ++state.reads;
  o.reading = null;
  host.read(o.words, o.sure, o.read, o.after);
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
    // the request's own words, when the reader found dictation around
    // them ("go to step five. The rotation speed is 4000.")
    const said = reading?.said;
    if (said && o.words.includes(said)) o.words = said;
    host.take(o, requests, why);
    state.followUpUntil = now + FOLLOW_UP_MS;
    // with the request it went on from; the reader takes only so much
    state.answered = (o.after ? `${o.after} ${o.words}` : o.words).slice(-ANSWERED_CHARS);
  };
  if (!reading) {
    // the reader is slow: said to sand by name, it gets a line
    if (o.sure && !superseded) return reply([{ kind: "failed" }], "not read in time");
    return host.skip(o, superseded ? "called again before it was read" : "not read in time");
  }
  if (reading.failed) return o.sure && !superseded ? reply([{ kind: "failed" }], "the reader failed") : host.skip(o, "the reader failed");
  // told to change the sheet ("sand, set the speed to 4000"): the
  // note's, like any dictation. No reply, not marked.
  const edit = (r) => r.kind === "unknown" && r.why === "edit";
  if (reading.requests.length && reading.requests.every(edit)) return host.skip(o, "a change: left to the note");
  // next to a request sand knows ("go to step 5 and set the speed to
  // 4000"): that one is done, and the words stay unmarked for the edit
  if (reading.requests.some(edit)) o.note = true;
  const requests = reading.requests.filter((r) => !edit(r));
  if (!reading.complete && (!requests.length || unknown(requests))) {
    // "hi sand, what is the" and nothing more
    if (o.sure && !superseded) return reply([{ kind: "unfinished" }], "the rest never came");
    return host.skip(o, superseded ? "called again before its rest came" : "the rest never came");
  }
  // dictation or talk to people, sand's name before it or not ("hi sand,
  // the rotation speed is 4000"): the note's. No reply, not marked.
  if (!reading.for_sand) return host.skip(o, "not said to sand");
  if (!requests.length || unknown(requests)) {
    // said to sand, and nothing it knows: by its own name, it gets the
    // sorry line, with the reader's reason (something else, unclear)
    if (o.sure && !superseded) return reply([requests[0] ?? { kind: "unknown" }], "no request sand knows");
    return host.skip(o, "no request sand knows");
  }
  return reply(requests, superseded ? "called again" : o.pieces.length > 1 ? "joined over a pause" : "read");
}

function advance(state, now, host) {
  if (state.open && now >= dueAt(state)) settle(state, now, host);
}

const known = (reading) => (reading.requests ?? []).filter((r) => r.kind !== "unknown");
// more may follow these words: they are cut, or a question that may go on
const mayGoOn = (reading) => !reading.failed && (!reading.complete || known(reading).some((r) => r.kind === "query"));

// The pieces [{text, at}] may be the open request's rest: joined to its
// words and read again. What it was without them is kept (before), for
// when the reading says they were not.
function join(state, pieces, host) {
  const o = state.open;
  o.before = { words: o.words, pieces: o.pieces, reading: o.reading, last: o.last };
  o.words = [o.words, ...pieces.map((p) => p.text.trim())].join(" ");
  o.pieces = [...o.pieces, ...pieces.map((p) => p.at)];
  o.last = pieces[pieces.length - 1].at;
  ask(state, host);
}

// the reader's answer to host.read: {for_sand, complete, requests}, or
// {failed: true}. One for words that have changed since is dropped.
export function decideReading(state, read, reading, now, host) {
  const o = state.open;
  if (!o || o.read !== read) return;
  o.reading = reading;
  const before = o.before;
  o.before = null;
  // The joined piece was not the request's rest when the request is
  // what it was without it ("what is empty" | "rotation speed 4000 for
  // all samples"): the piece is the note's, the request stands.
  // Only a reading that came says so: one that failed keeps the joined
  // words and the failure ("in step nine" must not be answered for the
  // step before it).
  if (before?.reading && known(before.reading).length && !reading.failed && (JSON.stringify(known(reading)) === JSON.stringify(known(before.reading)) || !known(reading).length)) {
    Object.assign(o, before);
  }
  const queued = o.queue;
  o.queue = [];
  if (queued.length && mayGoOn(o.reading)) {
    // heard while the reading was awaited: its rest, read again
    join(state, queued, host);
    return;
  }
  if (queued.length) settle(state, now, host);
  else advance(state, now, host);
  // a command was done: what was said after it is a piece of its own
  for (const { text, at } of queued) decidePiece(state, text, at, host);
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
  const call = called(piece, callWaits(state, now));
  state.pending = call.pending;
  if (call.pending) state.pendingUntil = now + CALL_MS;
  // sand's name: a new request, whatever was open
  if (call.named || call.pending) {
    if (state.open) settle(state, now, host, true);
    if (call.words) open(state, call.words, call, now, host);
    return;
  }
  // the timer should have fired: a late piece is not its rest
  if (state.open) advance(state, now, host);
  if (state.open && now >= state.open.at + MAX_HOLD_MS) settle(state, now, host);
  if (state.open) {
    const o = state.open;
    // not read yet: whether this piece is its rest is known when it is
    if (!o.reading) {
      o.queue.push({ text: piece, at: now });
      o.last = now;
    } else join(state, [{ text: piece, at: now }], host);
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
