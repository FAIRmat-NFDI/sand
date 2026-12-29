// Asks sand's reader (a language model, POST api/assistant/read) what
// the words ask for. The sheet goes as an outline: steps and column
// names, no values.

import { sheetOutline } from "./assistant-logic.js";

const TIMEOUT_MS = 7000; // a little over the server's own limit (TIMEOUT_S)

// → {for_sand, complete, said, requests}, or {failed: true}: never throws
// `sure`: sand's own name was heard before the words
// `before`: the request answered just before, for words without a call
export async function readWords(words, sure, before, pages, index) {
  try {
    const response = await fetch("api/assistant/read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ said: words, called: sure, before, shown: pages[index]?.position ?? 0, steps: sheetOutline(pages) }),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!response.ok) return { failed: true };
    const reading = await response.json();
    return Array.isArray(reading?.requests) ? reading : { failed: true };
  } catch {
    return { failed: true };
  }
}
