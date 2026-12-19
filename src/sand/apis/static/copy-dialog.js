// "New draft from it": the name of the draft, and the check of NOMAD
// against the batch's Excel while the user decides. Copy never waits for
// the check; what was shown is kept with the copy.

import { errorDetail } from "./api.js";
import { checkHeading, checkToKeep, differenceLine, failedCheck } from "./batch-check-logic.js";

const dialog = document.getElementById("copy-dialog");
const form = document.getElementById("copy-form");
const title = document.getElementById("copy-title");
const nameInput = document.getElementById("copy-name");
const statusEl = document.getElementById("copy-check-status");
const listEl = document.getElementById("copy-check-list");
const helpMark = document.getElementById("copy-check-help-mark");
const helpText = document.getElementById("copy-check-help");

let checks = 0; // the latest dialog's check wins
let shown = null; // the check on screen; null while checking
let answer = () => {};
let running = null; // the open dialog's check, aborted when it closes

// Resolves {name, check} on Copy, null on Cancel or Escape.
export function askCopy(batch, name) {
  const check = ++checks;
  title.textContent = "New draft from " + batch.name;
  nameInput.value = name;
  nameInput.placeholder = batch.name + " (draft)"; // the server's default
  show(null);
  showHelp(false);
  dialog.showModal();
  running = new AbortController();
  runCheck(batch, check, running.signal);
  return new Promise((resolve) => {
    answer = resolve;
  });
}

async function runCheck(batch, check, signal) {
  let result;
  try {
    const res = await fetch(
      "api/batches/" + encodeURIComponent(batch.upload_id) + "/" + encodeURIComponent(batch.entry_id) + "/check",
      { signal },
    );
    result = res.ok ? await res.json() : failedCheck(await errorDetail(res), res.status);
  } catch (err) {
    result = failedCheck(err.message);
  }
  if (check === checks && dialog.open) show(result);
}

function show(check) {
  shown = check;
  statusEl.textContent = checkHeading(check);
  const lines = check?.differences || [];
  listEl.replaceChildren(...lines.map((d) => {
    const li = document.createElement("li");
    li.textContent = differenceLine(d);
    return li;
  }));
  listEl.hidden = !lines.length;
}

// the "?" opens and closes its text; hovering also shows it (CSS)
function showHelp(open) {
  helpMark.setAttribute("aria-expanded", String(open));
  helpText.classList.toggle("open", open);
}

function close(result) {
  answer(result);
  answer = () => {};
  dialog.close();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  close({ name: nameInput.value.trim(), check: checkToKeep(shown) });
});
document.getElementById("copy-cancel").addEventListener("click", () => close(null));
helpMark.addEventListener("click", () => showHelp(helpMark.getAttribute("aria-expanded") !== "true"));
// Escape closes the open explanation first, then the dialog
dialog.addEventListener("cancel", (event) => {
  if (helpText.classList.contains("open")) {
    event.preventDefault();
    showHelp(false);
  }
});
dialog.addEventListener("close", () => {
  // the server's work for a check no one waits for stops with it
  running?.abort();
  answer(null);
});
