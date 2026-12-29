// The lab view's chat: what was said, as bubbles, oldest first. Your
// words on the right (the step's stored notes, this session's recordings
// piece by piece, the piece being spoken), sand's replies on the left.
// Pure functions: tested with node.

import { GAP, GREETINGS, NAMES } from "./voice/commands.js";

// a wake word that ends a stretch of text: "… Hi, Sand." before the request
const WAKE_AT_END = new RegExp(`(?<![a-z])(${GREETINGS})${GAP}(${NAMES})[^a-z]*$`, "i");

// A recording of this session: {draft, entryId, label, running, whole,
// startedAt, thinking, entries: [{kind: "piece", text, marks: [{from,
// to}]} | {kind: "reply", text, words}]}. `draft` is the entry id of
// the draft it was made in. Its pieces stay separate bubbles: the one
// stored text is the full view's. A recording is shown with the step it
// was made at, or whatever step is shown while it runs. `thinking`: how
// many readings sand is waiting for; while it runs, the chat shows "…"
// for them, so the wait for the model is not silence.
function bubblesOf(recording, time) {
  const bubbles = recording.entries.map((entry, i) => ({ ...entry, time: i === 0 ? time : "" }));
  if (recording.running && recording.thinking > 0) bubbles.push({ kind: "thinking", text: "", time: "" });
  return bubbles;
}

const noteBubble = (note) => ({ kind: note.pending ? "pending" : "note", text: note.text, time: note.datetime });

// notes: the shown step's stored notes, newest first (labNotes);
// recordings: this session's, oldest first; draft: the entry id of the
// shown draft; interim: the words being spoken, not final yet
export function chatItems(notes, recordings, draft, shownLabel, interim) {
  // a step label is in every draft: only this draft's recordings
  recordings = recordings.filter((r) => r.draft === draft);
  const byEntry = new Map(recordings.filter((r) => r.entryId).map((r) => [r.entryId, r]));
  const items = [];
  for (const note of [...notes].reverse()) {
    const recording = byEntry.get(note.id);
    if (recording?.whole) items.push(...bubblesOf(recording, note.datetime));
    else {
      // no pieces, or not all of them: the stored text is the note
      items.push(noteBubble(note));
      if (recording) items.push(...bubblesOf(recording, "").filter((entry) => entry.kind === "reply"));
    }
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

const spaced = (text) => text.replace(/\s+/g, " ").trim();

// The words of a stopped recording's live transcript that no piece
// holds: those made final after the stop. "" when the pieces hold it
// all; null when there is no transcript (no relay, or it broke off) or
// the pieces are not its start, so the pieces cannot stand for the note.
export function wordsAfterPieces(entries, transcript) {
  const full = spaced(transcript);
  const said = spaced(entries.filter((e) => e.kind === "piece").map((e) => e.text).join(" "));
  if (!full || !full.startsWith(said)) return null;
  return full.slice(said.length).trim();
}

// the last place of `part` in `text` outside the marks, or -1
function lastFree(text, part, marks) {
  let at = text.lastIndexOf(part);
  while (at >= 0 && marks.some((m) => at < m.to && at + part.length > m.from)) at = text.lastIndexOf(part, at - 1);
  return at;
}

// The words sand took as a request, marked in the piece bubbles they
// came from, as «…» in the stored note: from the wake word before them
// to their end. A request may span the end of one piece and the next
// (held and joined), or be a whole piece (a follow-up). Pieces without
// the words are skipped (held words whose rest never came).
export function markRequest(entries, words) {
  let rest = words.trim();
  let tail = false; // the end of the words found: the rest is older
  for (let i = entries.length - 1; i >= 0 && rest; i--) {
    const entry = entries[i];
    if (entry.kind !== "piece") continue;
    const { text, marks } = entry;
    let from = lastFree(text, rest, marks);
    let to = from + rest.length;
    if (from >= 0) {
      rest = "";
    } else {
      // the whole free start of the piece is the end of the words
      const free = text.slice(0, Math.min(text.length, ...marks.map((m) => m.from))).trim();
      if (!free || !rest.endsWith(free)) {
        if (tail) break;
        continue;
      }
      from = 0;
      to = free.length;
      rest = rest.slice(0, rest.length - free.length).trim();
      tail = true;
    }
    const before = Math.max(0, ...marks.filter((m) => m.to <= from).map((m) => m.to));
    const wake = WAKE_AT_END.exec(text.slice(before, from));
    if (wake) from = before + wake.index;
    marks.unshift({ from, to });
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
