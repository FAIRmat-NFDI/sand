// Edit mode's pure logic: what the Sheet card and the input tiles show
// for a job status. No DOM, so it runs under node's test runner.
// Where it decides as the server does, both are tested with
// tests/shared/decision_rules.json.

export function describeEditPhase(status) {
  switch (status.phase) {
    case "starting":
      return "Starting...";
    case "interpreting": {
      // counted over the updates the model is asked about: the earlier
      // ones were replayed from their saved answers
      const replayed = status.inputs_replayed ?? 0;
      const total = (status.inputs_total ?? 0) - replayed;
      if (replayed && !total) return "Checking the earlier updates...";
      const current = Math.min((status.inputs_done ?? 0) - replayed + 1, total || 1);
      return "Reading update " + current + " of " + (total || "?") + "...";
    }
    case "writing-sheet":
      return "Writing the edits...";
    default:
      return status.phase + "...";
  }
}

// the job's per-input reports, by the input's entry id
export function reportsByEntry(status) {
  const byEntry = {};
  for (const report of status.inputs || []) byEntry[report.entry_id] = report;
  return byEntry;
}

// ready edits nobody decided yet: neither confirmed nor rejected
export function pendingKeys(reports) {
  const keys = [];
  for (const report of reports) {
    const decided = new Set([...(report.confirmed || []), ...(report.rejected || [])]);
    for (const edit of report.ready || []) {
      if (!decided.has(edit.key)) keys.push(edit.key);
    }
  }
  return keys;
}

// The inputs (entry ids) whose report is not what the next run reads:
// one whose words changed or that is gone, and every one after it or
// after a decision above the last run did not know that changes the
// sheet they are read on. They are decided once read again. `items`:
// the inputs list, null when not loaded (words are then not compared).
// As the server decides it (`outdated_inputs`).
export function outdatedEntries(items, reports) {
  const texts = items ? new Map(items.map((item) => [item.entry_id, item.text])) : null;
  const ordered = Object.values(reports).sort((a, b) => a.input - b.input);
  const outdated = new Set();
  let stale = false;
  for (const report of ordered) {
    if (texts && texts.get(report.entry_id) !== report.text) stale = true;
    if (stale) outdated.add(report.entry_id);
    if (changesBelow(report)) stale = true;
  }
  return outdated;
}

// The inputs a running job counts as decided (null when none runs), and
// what stays kept: `kept` (from `unchangedAbove`) holds only for the
// workflow `job` this page started; another one (another tab's) may
// follow decisions this page did not see. The reservation ("starting")
// carries the last run's reports, none of them read yet.
export function freshReports(status, running, { kept, job }) {
  if (!running) return { fresh: null, kept: new Set() };
  const starting = status.job_id === "starting";
  const ours = starting || status.job_id === job ? kept : new Set();
  const reported = starting ? [] : (status.inputs || []).map((report) => report.entry_id);
  return { fresh: new Set([...ours, ...reported]), kept: ours };
}

// The inputs a new job leaves as they are (#215): those above the first
// one that changed since `status` (words revised, added or deleted), and
// one in `decided` (a round's unticks and re-ticks) itself. Same words
// on the same sheet: the job only replays them, so their reports stay
// shown; a decided one's report shows the decision.
export function unchangedAbove(items, status, decided = new Set()) {
  const kept = new Set();
  if (!items || !status) return kept;
  const ordered = [...(status.inputs || [])].sort((a, b) => a.input - b.input);
  for (const [i, item] of items.entries()) {
    const report = ordered[i];
    if (!report || report.entry_id !== item.entry_id) break;
    if (report.text !== item.text) break;
    // a decision is not read again (its report shows it): what comes
    // after it is
    kept.add(item.entry_id);
    if (decided.has(item.entry_id) || changesBelow(report)) break;
  }
  return kept;
}

// a decision the last run did not know that changes the sheet the
// inputs after it were read on; not a confirmation: they were read with it
function changesBelow(report) {
  return ["unconfirmed_since", "rejected_since", "unrejected_since"]
    .some((field) => (report[field] || []).length);
}

// the pending edits a word check marked: confirm all takes them too,
// its label says how many
export function checkedKeys(reports) {
  const marked = new Set();
  for (const report of reports) {
    for (const edit of report.ready || []) {
      if ((edit.checks || []).length) marked.add(edit.key);
    }
  }
  return pendingKeys(reports).filter((key) => marked.has(key));
}

// an input one of whose edits is confirmed and not held: by the report
// of its words, else by the inputs list (`applied`, from the file)
export function inputApplied(item, report) {
  if (report && report.text === item.text) {
    return written(report).length > 0;
  }
  return Boolean(item.applied);
}

// The warning before revising or deleting an applied input: the job
// rebuilds the sheet without its edits and reads the inputs after it
// again. Null for an input with nothing written.
export function rewriteWarning(action, items, reports, entryId) {
  const at = items.findIndex((item) => item.entry_id === entryId);
  if (at < 0 || !inputApplied(items[at], reports[entryId])) return null;
  const later = items.slice(at + 1).filter((item) => inputApplied(item, reports[item.entry_id])).length;
  const first = action === "delete"
    ? "This update was written into the draft. Deleting it takes its edits out of the draft."
    : "This update was written into the draft. Changing its words reads it again; its edits need your confirmation again.";
  if (!later) return first;
  return first + " " + (later === 1
    ? "The 1 written update after it is read again: where what it shows changes, it needs your decision again."
    : "The " + later + " written updates after it are read again: where what they show changes, they need your decision again.");
}

// What stands in the place of a text an input does not have
export function missingText(item) {
  if (item.transcribing) return "transcribing...";
  return item.status === "FAILED" ? "transcription failed" : "no text";
}

// The one-word state of an input, for the chip in its card header:
// what the job made of it, or where the job is with it. Null while it
// has no text (the body says why, `missingText`) and when no job is at
// work on this page.
// `outdated`: its report is read again before it is decided. `asked`:
// the running job is asking the model about it; the others it reaches
// keep their last state (a reused answer is no reading, #217).
export function inputState(item, report, jobRunning, canConfirm, outdated = false, asked = false) {
  if (!item.text) return null;
  const reported = report && report.text === item.text;
  const reading = jobRunning && asked;
  if (!reported) {
    // before `applied`: a revised applied note keeps it until reported
    if (reading) return { state: "reading", label: "Reading..." };
    if (item.applied) return { state: "applied", label: "Applied" };
    if (!canConfirm) return null;
    return { state: "waiting", label: "Waiting to be read" };
  }
  if (reading) return { state: "reading", label: "Reading..." };
  if (report.refused) return { state: "refused", label: "Not written" };
  // its count may change once read again
  if (outdated) return { state: "waiting", label: "Waiting to be read" };
  const pending = pendingKeys([report]).length;
  if (pending) {
    const label = pending === 1 ? "1 edit to confirm" : pending + " edits to confirm";
    // which new edit a lost decision was is not known (other keys):
    // only how many there were
    const before = report.decide_again || 0;
    if (!before) return { state: "ready", label };
    if (before >= pending) return { state: "ready", label: label + " again" };
    return { state: "ready", label: label + " · " + before + " decided before" };
  }
  if ((report.confirmed_since || []).length) return { state: "writing", label: "Confirmed, writing..." };
  if ((report.held || []).length) return { state: "held", label: "Confirmed, waiting for the updates above" };
  const rejected = (report.rejected || []).length;
  if ((report.confirmed || []).length || rejected) {
    // partly applied: the rest is told under the input, to rephrase
    const applied = (report.confirmed || []).length > 0;
    const parts = [applied ? "Applied" : "Rejected"];
    if (applied && rejected) parts.push(rejected + " rejected");
    if (report.unresolved) parts.push(report.unresolved + " unclear");
    if (report.not_applied) parts.push(report.not_applied + " not applied");
    return { state: applied ? "applied" : "rejected", label: parts.join(" · ") };
  }
  // found, but not settled, refused or already so: the reasons are
  // under the input
  if (report.unresolved) return { state: "unclear", label: "Unclear" };
  if (report.not_applied) return { state: "not-applied", label: "Not applied" };
  if (report.unchanged) return { state: "none", label: "Nothing to change" };
  return { state: "none", label: "No edit found" };
}

// the label of the button that confirms every pending edit
// `checked`: how many of them have a check
export function confirmAllLabel(pending, checked = 0) {
  const label = pending === 1 ? "Confirm the edit" : "Confirm all " + pending + " edits";
  if (!checked) return label;
  if (pending === 1) return label + ", with a check";
  if (checked === pending) return label + ", all with a check";
  return label + ", " + checked + " with a check";
}

// The inputs no job has read in these words: without a report, with a
// report of other words (revised), or a report without an input
// (deleted: with every input deleted, the job writes the original
// back). Empty while an input has no text yet.
export function inputsToRead(items, reports) {
  if (items.some((item) => !item.text)) return [];
  const ids = items
    .filter((item) => !reports[item.entry_id] || reports[item.entry_id].text !== item.text)
    .map((item) => item.entry_id);
  const present = new Set(items.map((item) => item.entry_id));
  for (const id of Object.keys(reports)) if (!present.has(id)) ids.push(id);
  return ids;
}

// Whether the changes start a recompute by themselves: there are some,
// and not the ones the last start was for (a failed job or round is not
// tried again for the same reason; Read again does). `readNow`: readKey
// of the inputs; `roundNow`: the round's body as JSON, "" without one;
// `last`: {read, round}, what the last start was for.
export function recomputeDue(changes, readNow, roundNow, last) {
  if (!changes) return false;
  if (roundNow) return roundNow !== last.round;
  return readNow !== last.read;
}

// What a failed job is not started again for: the inputs it was started
// for (`startedFor`, a readKey), so an update added while it ran still
// recomputes; the inputs shown when this page did not start it (a
// reload), null before they are loaded.
export function failedReadKey(startedFor, items) {
  if (startedFor) return startedFor;
  return items ? readKey(items) : null;
}

// what a job is started for: the inputs and their words. The same key
// after a failed job is the same failure, so it is not started again.
export function readKey(items) {
  return JSON.stringify(items.map((item) => [item.entry_id, item.text || ""]));
}

// the preview without the lines the ready edits already show, the words
// each came from (the input's own text is right above), and the coverage
// warning: it means part of the update made no edit, but it fires on the
// step named ("step 1 UV ozone cleaning") more often than on a dropped
// clause, so it is hidden until the check is precise (kit_known_gaps)
export function previewNotes(report) {
  const ready = report.ready || [];
  const shown = new Set(ready.map((edit) => edit.line));
  // the samples already at the value stand in the edit's samples cell
  for (const edit of ready) {
    if (edit.unchanged) shown.add(`   · ${edit.unchanged}, nothing to change`);
  }
  // a ready edit's checks show as its "Check:" lines (renderReport); its
  // "new term" mark is too much detail here
  let underReady = false;
  return (report.preview || "").split("\n").filter((line) => {
    if (!line.startsWith(" ")) underReady = shown.has(line);
    return line && !shown.has(line) && !/^\s+from "/.test(line)
      && !line.startsWith("⚠ no update in:")
      && !(underReady && /^\s+(⚠ check|· new term): /.test(line));
  });
}

const UNCLEAR = /^(ambiguous|disputed|not found): /;

// the preview lines that say no edit was made: an unclear part
// ("ambiguous", "disputed", "not found", "? sand could not propose")
// or a refused edit ("✗ not applied"), each with its indented lines.
// Indented "? doubt" lines under a ready edit are not.
export function problemLines(report) {
  const problems = new Set();
  let inProblem = false;
  for (const line of (report.preview || "").split("\n")) {
    if (!line.startsWith(" ")) {
      inProblem = line.startsWith("? ") || line.startsWith("✗ ") || UNCLEAR.test(line);
    }
    if (inProblem && line) problems.add(line);
  }
  return problems;
}

// the short form of a problem's first line, for the edits-only view:
// '? ambiguous: "the speed"' -> 'Ambiguous: "the speed"'; null for
// any other line
export function problemShort(line) {
  if (line.startsWith("? sand could not propose")) return "No edit proposed";
  // "? ambiguous": a report read before the ? went, until the next read
  const head = /^(?:(?:\? )?(ambiguous|disputed|not found)|✗ (not applied)): (.*)$/.exec(line);
  if (!head) return null;
  const kind = head[1] || head[2];
  return kind[0].toUpperCase() + kind.slice(1) + ": " + head[3];
}

// the line under an update a decision above changed: its earlier
// decisions match none of its edits now
export function resetNote(report) {
  const lost = report.decide_again || 0;
  if (!lost) return null;
  return "An update above changed what this one shows: "
    + (lost === 1 ? "your decision here is" : "your " + lost + " decisions here are")
    + " asked again.";
}

// the confirmed edits of a report the last run wrote: not confirmed
// since, not held for the updates above
function written(report) {
  const not = new Set([...(report.confirmed_since || []), ...(report.held || [])]);
  return (report.confirmed || []).filter((key) => !not.has(key));
}

// the confirmed edits the last run wrote
export function writtenCount(status) {
  let count = 0;
  for (const report of status.inputs || []) {
    if (!report.refused) count += written(report).length;
  }
  return count;
}

// What the sheet holds now, as rows of a table grouped by step: the
// job's own fold of its changelog (status.written: the last value of
// each cell, overlapping edits split by the samples each value is left
// on), in sheet order. `first` marks the first row of a step.
export function writtenEdits(status) {
  const rows = status.written.map((row) => ({ ...row }));
  let step = {}; // equal to no step, not even an undefined one
  for (const row of rows) {
    row.first = row.step !== step;
    step = row.step;
  }
  return rows;
}

// edits confirmed, withdrawn (their update revised or deleted),
// rejected or a rejection taken back, since the last run: the final
// sheet, or the sheet the later updates were read on, is not up to
// date with them
function sinceLastRun(report) {
  return [
    ...(report.confirmed_since || []), ...(report.unconfirmed_since || []),
    ...(report.rejected_since || []), ...(report.unrejected_since || []),
  ];
}

// Whether the server's answer about the final sheet ({block, at}, with
// the inputs list) has to be asked again: it was decided with another
// status than the shown one (`at`: its updated_at, null without one).
// Once per status (`askedFor`): the list can be ahead of the polled one.
export function sheetAnswerOld(answer, at, askedFor) {
  return answer.at !== at && askedFor !== at;
}

// Why the final sheet is not to download yet, or "": the server's reason
// (`answer.block`), null while it is not here.
export function sheetBlock({ running, answer }) {
  if (running) return "The updates are being read";
  if (!answer) return "Checking the draft";
  const why = answer.block || "";
  return why.charAt(0).toUpperCase() + why.slice(1);
}

// The Send dialog's question, naming the batch NOMAD will make: the
// first Nomad ID without its sample number (`batch`, null if not known).
export function sendQuestion(batch) {
  return (batch ? "Send this draft to NOMAD as the new batch " + batch + "?" : "Send this draft to NOMAD as a new batch?")
    + " NOMAD reads its Excel into the batch's entries; the recordings and notes stay here."
    + " After that the draft can't be changed: for a changed batch, start a new draft"
    + " from it, with new Nomad IDs for its samples.";
}

// The batch the Send dialog names, from the sheet view shown (`shown`:
// {batch, sha256, source}), only if that view is of the Excel Send
// sends: the last completed job's final, or the copied Excel before any
// job. Otherwise null: an edit may have changed the Nomad IDs since.
export function batchToSend(shown, status) {
  if (!shown) return null;
  const final = status?.phase === "completed" ? status.final : null;
  if (final) return shown.sha256 === final ? shown.batch : null;
  return !status && shown.source === "uploaded" ? shown.batch : null;
}

// The sent draft's link and note; `sent.name` is the batch's, "" if not known.
export function sentTexts(sent) {
  const batch = sent.name ? "batch " + sent.name : "a batch";
  return {
    link: sent.name ? "Sent as " + sent.name + ": open in NOMAD" : "Sent: open the batch in NOMAD",
    note: "This draft was sent to NOMAD as " + batch + " and can't be changed any more."
      + " For a changed batch, start a new draft from it (\"Other drafts\", then"
      + " \"Start a new draft\"); its samples need new Nomad IDs.",
  };
}

// Why it is not to send to NOMAD yet, or "". `round`: ticks changed here
// and not sent yet, which only this page knows.
export function sendBlock({ running, answer, round }) {
  if (round && !running) return "The ticks changed are not applied yet";
  return sheetBlock({ running, answer });
}

// Whether the reports are what the next run reads: every update read in
// its words, nothing decided since the last run. As the server decides
// it (`not_settled`). `items`: the inputs list, null when not loaded.
export function settled(status, items) {
  const reports = status.inputs || [];
  if (reports.some((report) => sinceLastRun(report).length)) return false;
  // inputsToRead is empty while a recording is transcribed (no job can
  // start then): that recording is not read either
  return !items || (items.every((item) => item.text) && !inputsToRead(items, reportsByEntry(status)).length);
}

function skippedWhy(report) {
  if (report.refused) return "not written: " + report.refused;
  const parts = [];
  if (report.unresolved) parts.push(count(report.unresolved, "part unclear", "parts unclear"));
  if (report.not_applied) parts.push(count(report.not_applied, "part not applied", "parts not applied"));
  return parts.join(" · ");
}

// What each update shows, to mark the ones a round changed once read
// again: its undecided edits and what is skipped
export function roundSnapshot(status) {
  const shown = {};
  for (const report of status.inputs || []) {
    const pending = new Set(pendingKeys([report]));
    shown[report.entry_id] = JSON.stringify([
      (report.ready || []).filter((edit) => pending.has(edit.key)).map((edit) => edit.line),
      skippedWhy(report),
    ]);
  }
  return shown;
}

// the status as the round leaves it before anything is read again: its
// unticks rejected, its restores open. Compared with after the round, a
// note's change is then what sand did, not the user's own untick (#238)
export function withRound(status, round) {
  if (!round) return status;
  const reject = new Set(round.reject.map((r) => r.key));
  const restore = new Set(round.restore);
  return {
    ...status,
    inputs: (status.inputs || []).map((report) => {
      const keys = new Set((report.ready || []).map((edit) => edit.key));
      return {
        ...report,
        rejected: [
          ...(report.rejected || []).filter((key) => !restore.has(key)),
          ...[...reject].filter((key) => keys.has(key)),
        ],
      };
    }),
  };
}

// the updates (entry ids) shown differently than in `before`
export function changedEntries(before, after) {
  if (!before) return new Set();
  return new Set(Object.keys(after).filter((id) => id in before && before[id] !== after[id]));
}

// how many decisions Reset all takes back
export function decisionCount(status) {
  return (status.inputs || []).reduce(
    (n, report) => n + (report.confirmed || []).length + (report.rejected || []).length, 0);
}

// those edits' keys, as one string: "" when the last run wrote everything.
// Each key says what happened to it: rejecting an edit again after
// taking the rejection back is a new decision, not the one written
const SINCE = {
  confirmed_since: "confirmed", unconfirmed_since: "withdrawn",
  rejected_since: "rejected", unrejected_since: "unrejected",
};

export function unwrittenKey(status) {
  return (status.inputs || [])
    .flatMap((report) => Object.entries(SINCE)
      .flatMap(([field, what]) => (report[field] || []).map((key) => what + " " + key)))
    .sort().join("\n");
}

function count(n, one, many) {
  return n === 1 ? "1 " + one : n + " " + many;
}

// the parts of a completed job's summary, in the researcher's terms
function summaryParts(status) {
  const reports = status.inputs || [];
  const parts = [];
  const written = writtenCount(status);
  if (written) parts.push(count(written, "edit written", "edits written"));
  const pending = pendingKeys(reports).length;
  if (pending) parts.push(count(pending, "edit waits", "edits wait") + " for your confirmation");
  const since = reports.reduce((n, report) => n + (report.confirmed_since || []).length, 0);
  if (since) parts.push(count(since, "edit confirmed", "edits confirmed") + ", being written");
  const rejected = reports.reduce((n, report) => n + (report.rejected || []).length, 0);
  if (rejected) parts.push(count(rejected, "edit rejected", "edits rejected"));
  const withdrawn = reports.reduce((n, report) => n + (report.unconfirmed_since || []).length, 0);
  if (withdrawn) parts.push(count(withdrawn, "edit", "edits") + " of a changed update, being taken out");
  const held = reports.reduce((n, report) => n + (report.held || []).length, 0);
  if (held) parts.push(count(held, "edit confirmed waits", "edits confirmed wait") + " for the updates above");
  const undone = reports.reduce((n, report) => n + (report.unrejected_since || []).length, 0);
  if (undone) parts.push(count(undone, "rejection", "rejections") + " taken back, the updates after it are read again");
  const refused = reports.filter((report) => report.refused).length;
  if (refused) parts.push(count(refused, "update could not", "updates could not") + " be written");
  // why decided edits wait again; other stale confirmations
  // (status.stale_confirmations) are not a line
  const again = reports.filter((report) => report.decide_again).length;
  if (again) {
    parts.push(count(again, "update was", "updates were") + " read again after an earlier update changed");
  }
  return parts;
}

// one line for a completed job, e.g.
// "2 edits written · 1 edit waits for your confirmation"
export function editSummary(status) {
  return summaryParts(status).join(" · ") || "Nothing written yet.";
}

// the name the server gave the download (RFC 6266), else the fallback
export function downloadFilename(contentDisposition, fallback) {
  const header = contentDisposition || "";
  const encoded = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1]);
    } catch { /* fall through */ }
  }
  const plain = header.match(/filename="([^"]*)"/i);
  return plain ? plain[1] : fallback;
}

// The question before Confirm all (#208): what is confirmed, and that
// every update is locked then, skipped parts too
export function confirmQuestion(status) {
  const reports = status.inputs || [];
  const keys = pendingKeys(reports);
  const updates = reports.filter((report) => pendingKeys([report]).length).length;
  const skipped = reports.filter((report) => skippedWhy(report)).length;
  let question = "Confirm " + count(keys.length, "edit", "edits") + " in "
    + count(updates, "update", "updates") + "? Then all updates are locked.";
  if (skipped) {
    question += " " + (skipped === 1 ? "1 update has" : skipped + " updates have") + " an unclear part, not applied.";
  }
  return question;
}

// the unticks of the last round whose edit is gone once read again (its
// key changed with the sheet), by entry id: `sent` from sentUnticks()
export function lostUnticks(sent, status) {
  const ready = new Map((status.inputs || []).map(
    (report) => [report.entry_id, new Set((report.ready || []).map((edit) => edit.key))]));
  const lost = {};
  for (const untick of sent) {
    if (ready.get(untick.entry)?.has(untick.key)) continue;
    (lost[untick.entry] ||= []).push(untick.line);
  }
  return lost;
}

// the Recompute button's label: the round's changes and the updates to read
export function recomputeLabel(changes) {
  return "Recompute (" + count(changes, "change", "changes") + ")";
}
