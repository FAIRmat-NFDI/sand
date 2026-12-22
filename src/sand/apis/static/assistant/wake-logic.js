// The request in a piece of the live transcript: the words after "hey
// sand" / "hi sand". A piece is what was said between two pauses, as the
// transcriber writes it ("Hi, Sand. Go to step 5."); the wake word's
// misspellings are the stop command's (voice/commands.js). Pure: tested
// with node.

import { GAP, GREETINGS, NAMES, stopSaidIn } from "../voice/commands.js";

const WAKE = new RegExp(`(^|[^a-z])(${GREETINGS})${GAP}(${NAMES})(?![a-z])[^a-z]*`, "gi");

// → {requests: [words, ...], pending}. `pending`: the piece ended on the
// wake word, so the next piece is the request. A piece that is today's
// stop command is left to the code that stops the recording.
export function requestsIn(piece, pending = false) {
  if (stopSaidIn(piece)) return { requests: [], pending: false };
  const text = piece.trim();
  const starts = [...text.matchAll(WAKE)];
  const requests = [];
  if (pending) {
    // the request the last piece's wake word was waiting for
    const before = (starts.length ? text.slice(0, starts[0].index) : text).trim();
    if (before) requests.push(before);
  }
  for (let i = 0; i < starts.length; i++) {
    const from = starts[i].index + starts[i][0].length;
    const to = i + 1 < starts.length ? starts[i + 1].index : text.length;
    const words = text.slice(from, to).trim();
    if (words) requests.push(words);
  }
  const last = starts[starts.length - 1];
  const endsOnWake = Boolean(last) && last.index + last[0].length >= text.length;
  return { requests, pending: endsOnWake };
}
