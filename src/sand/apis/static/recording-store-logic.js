// What the browser's storage holds of recordings (recording-store.js),
// and what the page makes of it at login: a recording that never ended
// (the tab died while it ran), one that ended but was not sent, one
// sent and kept as a local copy. Pure functions: tested with node.

// a running recording writes every FLUSH_MS; one whose last write is
// older than this at login is dead, a younger one may run in another tab
export const FLUSH_MS = 5000;
const ALIVE_MS = 3 * FLUSH_MS;

// A stored recording: {id, owner (the user's id), startedAt,
// lastWriteAt (ISO), experiment: {upload_id, entry_id, name}, label,
// mimeType, state: "running" | "stopped" | "unsent" | "sent",
// transcript (the live text so far), storeLive, assistant (the
// assistant's log so far or null), problem, sentAt, entryId}.

// The stored recordings of `owner` to offer on login, oldest first: cut
// short (the tab ended while it ran) or not sent. Another user's stay
// where they are, for that user. A running one written to within
// ALIVE_MS may run in another tab and is left alone for now; `again`
// says in how many ms to look again for it (0: nothing to look for). A
// reload right after a crash finds the record young and offers it
// then. A sent one is a copy.
export function toRecover(records, now, owner) {
  const items = [];
  let again = 0;
  for (const record of records) {
    if (record.owner !== owner || record.state === "sent") continue;
    const age = now - Date.parse(record.lastWriteAt);
    if (record.state === "running" && age < ALIVE_MS) {
      again = Math.max(again, ALIVE_MS - age);
      continue;
    }
    items.push({ record, cutShort: record.state === "running" });
  }
  items.sort((a, b) => Date.parse(a.record.startedAt) - Date.parse(b.record.startedAt));
  return { items, again };
}

// "12 min 40 s", "40 s"
export function durationText(startedAt, lastWriteAt) {
  const seconds = Math.max(0, Math.round((Date.parse(lastWriteAt) - Date.parse(startedAt)) / 1000));
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m ? `${m} min ${s} s` : `${s} s`;
}

// why a recovered recording is listed: the text after "Not uploaded:
// recording of 14:20 ("step 3") for Batch 7."
export function recoveredProblem(item) {
  if (!item.cutShort) return item.record.problem || "The upload did not finish.";
  const length = durationText(item.record.startedAt, item.record.lastWriteAt);
  return `It was cut short after ${length}: the page ended while recording. The audio up to then is here and is transcribed anew once sent.`;
}

// sent recordings stay on the device this long, a local copy of the
// audio and the text in case NOMAD lost them or is down (#308)
export const KEPT_DAYS = 3;

// the sent copies, newest first, and the ones to remove: sent longer
// ago than KEPT_DAYS
export function copies(records, now) {
  const sent = records.filter((r) => r.state === "sent");
  const limit = now - KEPT_DAYS * 24 * 3600 * 1000;
  return {
    kept: sent.filter((r) => Date.parse(r.sentAt) >= limit).sort((a, b) => Date.parse(b.sentAt) - Date.parse(a.sentAt)),
    expired: sent.filter((r) => Date.parse(r.sentAt) < limit),
  };
}

// Whether a recovered recording is still to send: its record is there
// and not sent. Another tab that listed the same record may have sent
// it meanwhile; the record then says sent (a copy), and sending it
// again would make a second input in NOMAD.
export function stillToSend(records, id) {
  const record = records.find((r) => r.id === id);
  return Boolean(record) && record.state !== "sent";
}

// 'Recording of 30 Dec, 14:20 ("3: Spin Coating") for Batch 7, 12 min 40 s, sent 14:41.'
export function copyText(record, locale = undefined) {
  const day = new Date(record.startedAt).toLocaleDateString(locale, { day: "numeric", month: "short" });
  const time = (iso) => new Date(iso).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  const label = record.label ? ` ("${record.label}")` : "";
  const length = durationText(record.startedAt, record.lastWriteAt);
  return `Recording of ${day}, ${time(record.startedAt)}${label} for ${record.experiment.name}, ${length}, sent ${time(record.sentAt)}.`;
}
