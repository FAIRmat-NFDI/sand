// The lab view's chat: what was said in the draft, as bubbles, oldest
// first. Your words on the right (the stored notes, this session's
// recordings piece by piece, the piece being spoken), sand's replies on
// the left.
// Pure functions: tested with node.

import { problemLines } from "./edit-logic.js";
import { GAP, GREETINGS, NAMES } from "./voice/commands.js";

// a wake word that ends a stretch of text: "… Hi, Sand." before the request
const WAKE_AT_END = new RegExp(`(?<![a-z])(${GREETINGS})${GAP}(${NAMES})[^a-z]*$`, "i");

// A recording of this session: {draft, entryId, label, running, whole,
// startedAt, thinking, entries: [{kind: "piece", text, marks: [{from,
// to}]} | {kind: "reply", text, words}]}. `draft` is the entry id of
// the draft it was made in. Its pieces stay separate bubbles: the one
// stored text is the full view's. `label`: the step shown when it
// started. `thinking`: how
// many readings sand is waiting for; while it runs, the chat shows "…"
// for them, so the wait for the model is not silence.
function bubblesOf(recording, time) {
  const bubbles = recording.entries.map((entry, i) => ({ ...entry, time: i === 0 ? time : "" }));
  if (recording.running && recording.thinking > 0) bubbles.push({ kind: "thinking", text: "", time: "" });
  return bubbles;
}

const noteBubble = (note) => ({ kind: note.pending ? "pending" : "note", text: note.text, time: note.datetime });

const spaced = (text) => text.replace(/\s+/g, " ").trim();

// What the edit job made of a note (its report): each edit it is ready
// to make, with its checks, then what it could not place, and why its
// confirmed edits were not written, when the sheet refused them
// (`refused`, as the full view says it). Deciding stays in the full
// view (#337). `edited`: the chat shows the words as
// heard, the report is of the note as changed by hand in the full view.
function proposalsBubble(report, edited) {
  const lines = [];
  for (const edit of report.ready || []) {
    lines.push({ kind: "edit", text: edit.line });
    for (const check of edit.checks || []) lines.push({ kind: "check", text: "check: " + check });
  }
  for (const line of problemLines(report)) lines.push({ kind: "problem", text: line.trim() });
  if (report.refused) lines.push({ kind: "problem", text: "Not written: " + report.refused });
  return { kind: "proposals", lines, edited, time: "" };
}

// After a note with text: what the job made of it (its report, when it
// is of these words), the dots while a job runs or the note was saved in
// this session and no run has read it yet, or why it is not read, in
// one line. Nothing for a note no run has seen when none runs.
function afterNote(note, recording, job) {
  if (note.pending) return [];
  const report = job.reports[note.id];
  if (report && spaced(report.text || "") === spaced(note.text)) return [proposalsBubble(report, Boolean(note.corrected))];
  if (job.running || (recording && !job.error)) return [{ kind: "thinking", text: "", time: "" }];
  if (job.error) return [{ kind: "failed", text: "Not read: " + job.error, time: "" }];
  return [];
}

const NO_JOB = { reports: {}, running: false, error: "" };

// The whole draft's chat, every step's notes in the order made. notes:
// its stored notes, newest first (labNotes); recordings: this
// session's, oldest first; draft: the entry id of the shown draft;
// interim: the words being spoken, not final yet; job: the edit job's
// reports by note id, whether one runs, and why no run reads the notes
// ("" for no reason): the last one's error, or a note with no text,
// which holds every run back. Each bubble carries the step label of
// its note (`label`), for the dividers.
export function chatItems(notes, recordings, draft, interim, job = NO_JOB) {
  recordings = recordings.filter((r) => r.draft === draft);
  const byEntry = new Map(recordings.filter((r) => r.entryId).map((r) => [r.entryId, r]));
  const items = [];
  const add = (label, bubbles) => items.push(...bubbles.map((bubble) => ({ ...bubble, label })));
  for (const note of [...notes].reverse()) {
    const recording = byEntry.get(note.id);
    const label = note.label || "";
    if (recording?.whole) add(label, bubblesOf(recording, note.datetime));
    else {
      // no pieces, or not all of them: the stored text is the note
      add(label, [noteBubble(note)]);
      if (recording) add(label, bubblesOf(recording, "").filter((entry) => entry.kind === "reply"));
    }
    add(label, afterNote(note, recording, job));
  }
  const placed = new Set(notes.map((n) => n.id));
  for (const recording of recordings) {
    if (recording.entryId && placed.has(recording.entryId)) continue;
    add(recording.label || "", bubblesOf(recording, recording.startedAt));
    // saved, not yet in the notes list: a run will read it
    if (recording.entryId && !job.error) add(recording.label || "", [{ kind: "thinking", text: "", time: "" }]);
  }
  const running = recordings.find((r) => r.running);
  if (interim) add(running ? running.label || "" : items[items.length - 1]?.label || "", [{ kind: "typing", text: interim, time: "" }]);
  return items;
}

// "2: Spin Coating" -> "at step 2 · Spin Coating"; a note made in the
// full view has no step
function dividerText(label) {
  if (!label) return "in the full view";
  const step = /^(\d+): (.*)$/.exec(label);
  return step ? `at step ${step[1]} \u00b7 ${step[2]}` : "at " + label;
}

// The chat with a line wherever the step changes: the step on the
// screen when the note was started, which is the step its words are
// read for when they name none.
export function stepDividers(items) {
  const out = [];
  let last = null;
  for (const item of items) {
    if (item.label !== last) out.push({ kind: "divider", text: dividerText(item.label), time: "" });
    last = item.label;
    out.push(item);
  }
  return out;
}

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
