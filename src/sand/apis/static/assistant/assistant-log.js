// The assistant's log of one recording, sent with the recording (the
// event `assistant` in sheet_edit/): every utterance it saw and every
// request, with the parse and the reply. Pure: tested with node.

const seconds = (ms) => Math.round(ms) / 1000;

export function startLog(stepLabel, startedAt) {
  return { step_label: stepLabel, startedAt, heard: [], requests: [] };
}

// an utterance of the live transcript, `now` in ms as `startedAt`;
// `pending`: a wake word from the previous utterance was waiting for it
export function heard(log, text, now, pending) {
  log.heard.push({ at: seconds(now - log.startedAt), text, pending: Boolean(pending) });
}

// `pieces` [{at, text}]: the utterances the words came from (`at` as in
// `heard`) and the words each gave, for whoever marks them in the note
export function requested(log, now, { words, sure, request, reply, taken, why, pieces }) {
  log.requests.push({
    at: seconds(now - log.startedAt),
    words,
    sure,
    parsed: request,
    reply,
    taken,
    ...(why ? { why } : {}),
    ...(pieces ? { pieces: pieces.map((p) => ({ at: seconds(p.at - log.startedAt), text: p.text })) } : {}),
  });
}

// what is sent: null when the assistant saw nothing (no field at all)
export function finished(log) {
  if (!log || !log.heard.length) return null;
  const { startedAt, ...sent } = log;
  return sent;
}
