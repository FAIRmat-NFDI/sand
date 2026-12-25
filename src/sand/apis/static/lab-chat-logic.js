// The lab view's chat: what was said, as bubbles, oldest first. Your
// words on the right (the step's stored notes, this session's recordings
// piece by piece, the piece being spoken), sand's replies on the left.
// Pure functions: tested with node.

import { GAP, GREETINGS, NAMES } from "./voice/commands.js";

// a wake word that ends a stretch of text: "… Hi, Sand." before the request
const WAKE_AT_END = new RegExp(`(?<![a-z])(${GREETINGS})${GAP}(${NAMES})[^a-z]*$`, "i");

// A recording of this session: {entryId, label, running, startedAt,
// entries: [{kind: "piece", text, marks: [{from, to}]} | {kind: "reply",
// text, words}]}. Its pieces stay separate bubbles: the one stored text
// is the full view's. A recording is shown with the step it was made at,
// or whatever step is shown while it runs.
function bubblesOf(recording, time) {
  return recording.entries.map((entry, i) => ({ ...entry, time: i === 0 ? time : "" }));
}

// notes: the shown step's stored notes, newest first (labNotes);
// recordings: this session's, oldest first; interim: the words being
// spoken, not final yet
export function chatItems(notes, recordings, shownLabel, interim) {
  const byEntry = new Map(recordings.filter((r) => r.entryId).map((r) => [r.entryId, r]));
  const items = [];
  for (const note of [...notes].reverse()) {
    const recording = byEntry.get(note.id);
    if (recording) items.push(...bubblesOf(recording, note.datetime));
    else items.push({ kind: note.pending ? "pending" : "note", text: note.text, time: note.datetime });
  }
  const placed = new Set(notes.map((n) => n.id));
  for (const recording of recordings) {
    if (recording.entryId && placed.has(recording.entryId)) continue;
    if (!recording.running && recording.label !== shownLabel) continue;
    items.push(...bubblesOf(recording, recording.startedAt));
  }
  if (interim) items.push({ kind: "typing", text: interim, time: "" });
  return items;
}

// The words sand took as a request, marked in the piece bubbles they
// came from, as «…» in the stored note: from the wake word before them
// to their end. A request may span the end of one piece and the next
// (held and joined), or be a whole piece (a follow-up).
export function markRequest(entries, words) {
  let rest = words.trim();
  for (let i = entries.length - 1; i >= 0 && rest; i--) {
    const entry = entries[i];
    if (entry.kind !== "piece") continue;
    const limit = Math.min(entry.text.length, ...entry.marks.map((m) => m.from));
    const head = entry.text.slice(0, limit);
    let from;
    let to;
    const at = head.lastIndexOf(rest);
    if (at >= 0) {
      from = at;
      to = at + rest.length;
      rest = "";
    } else if (rest.endsWith(head.trim())) {
      from = 0;
      to = head.trimEnd().length;
      rest = rest.slice(0, rest.length - head.trim().length).trim();
    } else break;
    const wake = WAKE_AT_END.exec(head.slice(0, from));
    if (wake) from = wake.index;
    entry.marks.unshift({ from, to });
  }
}

// a piece's text cut at its marks: [{text, said}] in order
export function pieceParts(entry) {
  const parts = [];
  let at = 0;
  for (const mark of [...entry.marks].sort((a, b) => a.from - b.from)) {
    if (mark.from > at) parts.push({ text: entry.text.slice(at, mark.from), said: false });
    parts.push({ text: entry.text.slice(mark.from, mark.to), said: true });
    at = mark.to;
  }
  if (at < entry.text.length) parts.push({ text: entry.text.slice(at), said: false });
  return parts;
}
