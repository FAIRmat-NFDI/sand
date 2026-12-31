// The little of a browser page that live-transcript.js and voice/speech.js
// touch, so they run under node: elements by id, the page's address, a
// relay socket the test drives, an audio player whose play the test
// settles, and a fetch the test answers.

export function installFakePage() {
  const elements = new Map();
  globalThis.document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, { id, hidden: false, textContent: "", checked: true, listeners: {}, addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); } });
      return elements.get(id);
    },
  };
  globalThis.window = { location: { href: "http://localhost/sand/" } };
  globalThis.WebSocket = FakeWebSocket;
  globalThis.Audio = FakeAudio;
  let urls = 0;
  const revoked = [];
  URL.createObjectURL = () => `blob:${(urls += 1)}`;
  URL.revokeObjectURL = (url) => revoked.push(url);
  // long timers (a stop's 12 s deadline) must not keep the test alive
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...args) => {
    const timer = realSetTimeout(fn, ms, ...args);
    timer.unref?.();
    return timer;
  };
  const fetches = [];
  globalThis.fetch = () => new Promise((resolve, reject) => fetches.push({ resolve, reject }));
  return { elements, fetches, revoked };
}

export class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static last = null;
  constructor(url) {
    this.url = url;
    this.readyState = FakeWebSocket.CONNECTING;
    this.sent = [];
    FakeWebSocket.last = this;
  }
  send(data) {
    this.sent.push(data);
  }
  close() {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.();
  }
  // the relay is up and sends a message
  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.receive({ type: "relay-ready" });
  }
  receive(msg) {
    this.onmessage({ data: JSON.stringify(msg) });
  }
}

export class FakeAudio {
  static last = null;
  constructor() {
    this.src = "";
    this.paused = 0;
    this.plays = []; // {src, resolve, reject}: the test settles each play()
    this.listeners = {};
    FakeAudio.last = this;
  }
  addEventListener(type, fn) {
    (this.listeners[type] ??= []).push(fn);
  }
  play() {
    return new Promise((resolve, reject) => this.plays.push({ src: this.src, resolve, reject }));
  }
  pause() {
    this.paused += 1;
  }
}

// a final or interim piece as the relay sends it
export const piece = (transcript, { final = true, speechFinal = false } = {}) => ({
  is_final: final,
  speech_final: speechFinal,
  channel: { alternatives: [{ transcript }] },
});

// lets promises settled so far run their continuations
export const tick = () => new Promise((resolve) => setImmediate(resolve));
