// Live transcription while recording (best-effort): chunks stream to
// sand's Deepgram relay in parallel with the local accumulation; if the
// relay is off or fails, recording works unchanged.

// One object per relay connection: handlers close over it, so a socket
// that outlives its recording (draining finals) can never touch the next
// recording's state. Two separate things:
// - `liveConn` is the connection whose text the panel shows: the latest
//   recording's, until cleared. Only it paints.
// - Each connection's lifecycle is its own: once stopped it always
//   flushes and saves its transcript, whoever owns the panel; only a
//   discarded one is closed without flushing.
// Audio chunks go to their recording's own connection (sendLiveChunk).
let liveConn = null;
// Get the text of the running recording whenever it grows: the whole
// text, the utterance still open (not yet given to the final handlers)
// with its words not yet final, and the recording (its connection).
const textHandlers = [];

export function onLiveText(handler) {
  textHandlers.push(handler);
}

// Get each utterance of the running recording as it ends: what was said
// between two pauses, and the recording it belongs to (its connection,
// to tell two recordings apart). Called in the order registered.
const finalHandlers = [];

// voice/speech.js: whether a transcript piece is sand's own voice, heard
// by the microphone while it speaks; such a piece is not the user's
let echo = () => false;
export function setEchoFilter(filter) {
  echo = filter;
}

export function onLiveFinal(handler) {
  finalHandlers.push(handler);
}

const liveTranscriptEl = document.getElementById("live-transcript");
const liveFinalEl = document.getElementById("live-final");
const liveInterimEl = document.getElementById("live-interim");

// the open sheet's words, for the transcriber to listen for (lab.js
// sets them from the pages; the relay adds them to its key terms)
let sheetTerms = [];
export function setLiveTerms(terms) {
  sheetTerms = terms;
}

function liveTranscriptUrl() {
  const url = new URL("api/live-transcript", window.location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  for (const term of sheetTerms) url.searchParams.append("term", term);
  return url.toString();
}

// Clears the text a finished recording left in the panel, when something
// else starts (a file upload, voice mode, another experiment). Giving up
// the panel does not touch the connection: a stop still draining is
// saved complete, its late finals just no longer paint.
export function clearLiveTranscript() {
  // a running recording keeps its text
  if (liveConn && !liveConn.stopped) return;
  liveConn = null;
  clearLivePanel();
}

export function clearLivePanel() {
  liveFinalEl.textContent = "";
  liveInterimEl.textContent = "";
  liveTranscriptEl.hidden = true;
}

export function startLiveTranscript() {
  clearLivePanel();
  let ws;
  try {
    ws = new WebSocket(liveTranscriptUrl());
  } catch (err) {
    return null;
  }
  const conn = {
    ws,
    ready: false,
    stopped: false,
    // MediaRecorder's FIRST chunk carries the WebM container header, so
    // chunks produced before the relay is ready are queued, not dropped.
    queue: [],
    // finals accumulate here (not read back from the DOM), so the value
    // resolved on close is this recording's text even if another
    // recording has taken over the panel meanwhile
    finals: "",
    // the finals of the utterance still being spoken
    utterance: "",
    // a discarded recording has nothing to save: closed without flushing
    discarded: false,
    finish: null,
    done: null,
  };
  conn.done = new Promise((resolve) => {
    conn.finish = resolve;
  });
  liveConn = conn;

  ws.onmessage = (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (err) {
      return;
    }
    if (msg.type === "relay-ready") {
      if (conn.discarded) {
        ws.close();
        return;
      }
      conn.ready = true;
      if (liveConn === conn) liveTranscriptEl.hidden = false;
      for (const chunk of conn.queue) ws.send(chunk);
      conn.queue = [];
      // recording already stopped while we were connecting: the queued
      // chunks (header included) are sent above, now ask for the flush
      if (conn.stopped) ws.send(JSON.stringify({ type: "relay-stop" }));
      return;
    }
    // is_final closes a stretch of audio, not a sentence: one utterance
    // can come as several finals ("Hi Sand, go to step" + "five."). The
    // pause is speech_final, or UtteranceEnd when noise hides it.
    const utteranceEnded = () => {
      const said = conn.utterance;
      conn.utterance = "";
      if (said && !conn.stopped) for (const handler of finalHandlers) handler(said, conn);
    };
    if (msg.type === "UtteranceEnd") {
      utteranceEnded();
      return;
    }
    const alt = msg.channel && msg.channel.alternatives && msg.channel.alternatives[0];
    if (!alt) return;
    // sand's own voice: not the user's words, but a pause after it still
    // ends the utterance
    if (alt.transcript && echo(alt.transcript)) alt.transcript = "";
    if (msg.is_final) {
      if (alt.transcript) {
        conn.finals += (conn.finals ? " " : "") + alt.transcript;
        conn.utterance += (conn.utterance ? " " : "") + alt.transcript;
      }
      // the pause can come on an empty final
      if (msg.speech_final) utteranceEnded();
    }
    if (liveConn === conn) {
      // drain finals of a stopped recording still render, unless a newer
      // recording owns the panel or it was cleared
      if (msg.is_final) {
        liveFinalEl.textContent = conn.finals;
        liveInterimEl.textContent = "";
      } else {
        liveInterimEl.textContent = alt.transcript || "";
      }
      if (!conn.stopped) {
        const interim = msg.is_final ? "" : alt.transcript || "";
        const text = msg.is_final ? conn.finals : conn.finals + " " + interim;
        const open = (conn.utterance + " " + interim).trim();
        for (const handler of textHandlers) handler(text, open, conn);
      }
    }
  };
  // clean completion only: a close after a requested stop carries the
  // finals; an unexpected close resolves empty, so a half-dead stream
  // can never be saved as a complete transcript (whisper covers it)
  ws.onclose = () => conn.finish(conn.stopped ? conn.finals.trim() : "");
  return conn;
}

// The final text so far, for the browser's storage while recording.
// "" once the relay died: a half-dead stream is no transcript, whisper
// covers it (as stopLiveTranscript resolves).
export function liveTextSoFar(conn) {
  if (!conn || (conn.ws.readyState === WebSocket.CLOSED && !conn.stopped)) return "";
  return conn.finals.trim();
}

export function sendLiveChunk(conn, chunk) {
  if (!conn || conn.stopped) return;
  if (conn.ready && conn.ws.readyState === WebSocket.OPEN) {
    conn.ws.send(chunk);
  } else if (conn.ws.readyState !== WebSocket.CLOSED) {
    conn.queue.push(chunk);
  }
}

// Resolves with this recording's final transcript once the relay socket
// has closed - Deepgram's LAST finals arrive after the stop message, so
// reading any earlier would truncate the text. Without `conn`, stops the
// connection the panel shows. discard: the recording is thrown away, so
// the socket closes without flushing and the panel is given up.
export function stopLiveTranscript(conn = liveConn, discard = false) {
  if (!conn) return Promise.resolve("");
  if (discard) {
    conn.discarded = true;
    if (liveConn === conn) liveConn = null;
    if (conn.ws.readyState !== WebSocket.CLOSED) conn.ws.close();
  }
  if (conn.stopped) return conn.done;
  conn.stopped = true;
  const ws = conn.ws;
  if (!discard && ws.readyState === WebSocket.OPEN && conn.ready) {
    // ask sand to flush Deepgram; the remaining finals arrive before close
    ws.send(JSON.stringify({ type: "relay-stop" }));
  }
  // not ready yet: keep the socket - the relay-ready handler flushes the
  // queued chunks and sends relay-stop itself. Either way, give up after
  // a deadline so the upload can never hang on a wedged socket.
  setTimeout(() => {
    if (ws.readyState !== WebSocket.CLOSED) ws.close();
    conn.finish(""); // a wedged socket is not a clean completion
  }, 12000);
  if (ws.readyState === WebSocket.CLOSED) conn.finish("");
  return conn.done;
}

// --- save-live-transcript toggle -----------------------------------
// The user decides per recording whether the live text is stored
// (whisper skipped) or display-only (whisper transcribes). The server
// config only sets the default; the last choice is remembered locally.

const storeLiveLabel = document.getElementById("store-live-label");
const storeLiveToggle = document.getElementById("store-live-toggle");
const STORE_LIVE_KEY = "sand.storeLiveTranscript";

export function storeLiveChosen() {
  return !storeLiveLabel.hidden && storeLiveToggle.checked;
}

export async function initLiveToggle() {
  storeLiveToggle.addEventListener("change", () => {
    try { localStorage.setItem(STORE_LIVE_KEY, String(storeLiveToggle.checked)); } catch { /* ignore */ }
  });
  try {
    const res = await fetch("ui-config");
    const cfg = await res.json();
    if (!cfg.live_transcript_available) return; // no relay: keep hidden
    let remembered = null;
    try { remembered = localStorage.getItem(STORE_LIVE_KEY); } catch { /* ignore */ }
    storeLiveToggle.checked =
      remembered === null ? Boolean(cfg.store_live_transcript) : remembered === "true";
    storeLiveLabel.hidden = false;
  } catch { /* toggle stays hidden; recording works without it */ }
}
