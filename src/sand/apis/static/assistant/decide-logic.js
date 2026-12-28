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

import { pageOf } from "../lab-logic.js";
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

// The open request:
//   parts [{at, text}]: the pieces it is made of, each with the words it
//     gave (a part of that piece as heard). Only pieces a reading took
//     for the request are in it.
//   reading: the reader's reading of those words, null until it comes.
//   candidate {parts}: pieces heard after, read together with the
//     request to see whether they are its rest; they become parts only
//     when that reading says so.
//   queue: pieces heard while a reading is on its way.
//   sure, named: how sand was called. after: the request answered just
//   before, when these words came without a call. at: when it began.
//   last: when its words were last heard. read: the number of the
//   reading on its way.
//
// host.read(words, sure, read, before): ask the reader; `before` is
//   the request answered just before, for words said without a call in
//   the window after it ("in step nine" alone says nothing); its answer
//   comes back through decideReading with the same `read`.
// host.take(said, requests, why): act on the requests and reply.
// host.skip(said, why): only log.
//   said {words, sure, pieces [{at, text}], marked}: the request's own
//   words, piece by piece. marked: they were said to sand and are to be
//   marked so in the note. Never the words of a piece no reading took
//   for the request: those are the note's.

const wordsOf = (parts) => parts.map((p) => p.text).join(" ");

function open(state, words, { sure, named }, now, host) {
  const after = !named && now < state.followUpUntil ? state.answered : "";
  state.open = { parts: [{ at: now, text: words }], sure, named, after, at: now, last: now, read: 0, reading: null, candidate: null, queue: [] };
  ask(state, state.open.parts, host);
}

function ask(state, parts, host) {
  const o = state.open;
  o.read = ++state.reads;
  host.read(wordsOf(parts), o.sure, o.read, o.after);
}

const known = (requests) => requests.filter((r) => r.kind !== "unknown");
const isEdit = (r) => r.kind === "unknown" && r.why === "edit";
// how long a reading's words wait for more: they are cut, or a
// question that may go on; a command does not wait
const waitOf = (reading) => (!reading.complete ? HOLD_MS : reading.requests.some((r) => r.kind === "query") ? SETTLE_MS : 0);

// When the open request is settled if nothing more happens. While a
// reading is on its way that is the longest wait: the reader has its
// own time limit, well before it.
export function dueAt(state) {
  const o = state.open;
  if (!o) return Infinity;
  if (!o.reading || o.candidate) return o.at + MAX_HOLD_MS;
  if (o.reading.failed) return o.last;
  return Math.min(o.at + MAX_HOLD_MS, o.last + waitOf(o.reading));
}

// The parts of the pieces that are the request's own words, as the
// reader cut them out of all the words ("go to step five. The rotation
// speed is 4000." is "go to step five."). null: they are not in the
// words.
function cut(parts, said) {
  const from = wordsOf(parts).indexOf(said);
  if (from < 0) return null;
  const to = from + said.length;
  const own = [];
  let at = 0;
  for (const part of parts) {
    const [start, end] = [Math.max(from, at), Math.min(to, at + part.text.length)];
    if (start < end) own.push({ at: part.at, text: part.text.slice(start - at, end - at).trim() });
    at += part.text.length + 1;
  }
  return own.filter((p) => p.text);
}

// The open request ends here: acted on, answered, or dropped.
// superseded: the user called sand again before it was settled.
// unread: pieces that may have been its rest were not read (the reader
// failed on them, or did not answer in time).
function settle(state, now, host, { superseded = false, unread = false } = {}) {
  const o = state.open;
  state.open = null;
  const reading = o.reading;
  const said = (parts, marked) => ({ words: wordsOf(parts), sure: o.sure, pieces: parts, marked });
  const skip = (why) => host.skip(said(o.parts, false), why);
  const reply = (requests, why, parts, marked) => {
    const told = said(parts, marked);
    host.take(told, requests, why);
    state.followUpUntil = now + FOLLOW_UP_MS;
    // with the request it went on from; the reader takes only so much
    state.answered = (o.after ? `${o.after} ${told.words}` : told.words).slice(-ANSWERED_CHARS);
  };
  // No reading says these words were for sand: nothing of them is
  // marked. Said to sand by name, the user gets a line.
  if (!reading || reading.failed) {
    const why = superseded ? "called again before it was read" : reading ? "the reader failed" : "not read in time";
    return o.sure && !superseded ? reply([{ kind: "failed" }], why, o.parts, false) : skip(why);
  }
  // dictation or talk to people, sand's name before it or not ("hi sand,
  // the rotation speed is 4000"): the note's. No reply.
  if (!reading.for_sand) return skip("not said to sand");
  // Told to change the sheet ("sand, set the speed to 4000"): the
  // note's too. Next to a request sand knows ("go to step 5 and set the
  // speed to 4000") that one is done, and the words stay unmarked for
  // the edit.
  if (reading.requests.length && reading.requests.every(isEdit)) return skip("a change: left to the note");
  const requests = reading.requests.filter((r) => !isEdit(r));
  // the request's own words; when the reader's cut cannot be placed in
  // them, what is the request's is not known: nothing is marked
  const own = reading.said ? cut(o.parts, reading.said) : o.parts;
  const parts = own?.length ? own : o.parts;
  const marked = Boolean(own?.length) && reading.said !== null && requests.length === reading.requests.length;
  if ((unread || o.candidate) && !superseded) return reply([{ kind: "failed" }], "its rest was not read", parts, marked);
  if (!reading.complete && !known(requests).length) {
    // "hi sand, what is the" and nothing more
    return o.sure && !superseded ? reply([{ kind: "unfinished" }], "the rest never came", parts, marked) : skip(superseded ? "called again before its rest came" : "the rest never came");
  }
  if (!known(requests).length) {
    // said to sand, and nothing it knows: by its own name, it gets the
    // sorry line, with the reader's reason (something else, unclear)
    return o.sure && !superseded ? reply([requests[0] ?? { kind: "unknown" }], "no request sand knows", parts, marked) : skip("no request sand knows");
  }
  return reply(requests, superseded ? "called again" : o.parts.length > 1 ? "joined over a pause" : "read", parts, marked);
}

function advance(state, now, host) {
  if (state.open && now >= dueAt(state)) settle(state, now, host);
}

// Pieces [{text, at}] heard after the request's words may be its rest:
// read together with it. They are the request's only if that reading
// says so (decideReading).
function tryRest(state, pieces, host) {
  const o = state.open;
  o.candidate = { parts: [...o.parts, ...pieces.map((p) => ({ at: p.at, text: p.text.trim() }))] };
  ask(state, o.candidate.parts, host);
}

// The pieces read with the request were its rest: the reading names
// another request than before ("... in step nine"), or goes on with
// words that named none yet ("what is the" | "thickness"). The same
// request, or none, says they were not ("what is empty" | "rotation
// speed 4000 for all samples").
function isRest(before, reading) {
  const [had, has] = [known(before.requests), known(reading.requests)];
  if (!had.length) return reading.for_sand;
  return has.length > 0 && JSON.stringify(has) !== JSON.stringify(had);
}

// the reader's answer to host.read: {for_sand, complete, said,
// requests}, or {failed: true}. One for words asked before the last is
// dropped.
export function decideReading(state, read, reading, now, host) {
  const o = state.open;
  if (!o || o.read !== read) return;
  const queued = o.queue;
  o.queue = [];
  const afresh = () => queued.forEach(({ text, at }) => decidePiece(state, text, at, host));
  if (o.candidate) {
    const { parts } = o.candidate;
    o.candidate = null;
    // Not the rest, or not known: the request ends as it was, and what
    // was heard since is decided on its own. A reading that failed
    // must not answer the request without what may have been its rest.
    if (reading.failed || !isRest(o.reading, reading)) {
      settle(state, now, host, { unread: Boolean(reading.failed) });
      return afresh();
    }
    o.parts = parts;
    o.last = parts[parts.length - 1].at;
  }
  o.reading = reading;
  // heard while the reading was on its way: the rest, if more may follow
  if (queued.length && !reading.failed && waitOf(reading) > 0) return tryRest(state, queued, host);
  if (queued.length) settle(state, now, host);
  else advance(state, now, host);
  afresh();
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
    if (state.open) settle(state, now, host, { superseded: true });
    if (call.words) open(state, call.words, call, now, host);
    return;
  }
  // the timer should have fired: a late piece is not its rest
  advance(state, now, host);
  const o = state.open;
  if (o) {
    // a reading is on its way: what this piece is, is known when it comes
    if (!o.reading || o.candidate) o.queue.push({ text: piece, at: now });
    else tryRest(state, [{ text: piece, at: now }], host);
    return;
  }
  // a retry without the call, or a call misheard: the reader says
  // whether it was for sand at all
  if (call.words) open(state, call.words, call, now, host);
  else if (now < state.followUpUntil && piece.trim()) open(state, piece.trim(), { sure: false, named: false }, now, host);
}

// The page a step action asks for: its index, or -1 when the sheet has
// none (a step that is not there, next at the last, previous at the
// first, an action that is not about steps). The Experiment Info
// (position 0) is no step: "previous" stops at step 1, its name and
// the strip lead to it.
export function pageAsked(request, pages, index) {
  if (request.action === "step") return pages.indexOf(pageOf(request.step, pages));
  if (request.action === "next") return index + 1 < pages.length ? index + 1 : -1;
  if (request.action === "previous") return index > 0 && pages[index - 1].position !== 0 ? index - 1 : -1;
  return -1;
}
