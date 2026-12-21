// "New draft from it": the name of the draft, the Date, Project_Name,
// Batch and Subbatch its Excel starts with, and the check of NOMAD
// against the batch's Excel while the user decides. Copy waits for the
// fields, never for the check; what was shown is kept with the copy.

import { errorDetail } from "./api.js";
import { checkHeading, checkToKeep, differenceLine, failedCheck } from "./batch-check-logic.js";
import { fieldsToSend, startValue } from "./copy-dialog-logic.js";

const dialog = document.getElementById("copy-dialog");
const form = document.getElementById("copy-form");
const title = document.getElementById("copy-title");
const nameInput = document.getElementById("copy-name");
const statusEl = document.getElementById("copy-check-status");
const listEl = document.getElementById("copy-check-list");
const helpMark = document.getElementById("copy-check-help-mark");
const helpText = document.getElementById("copy-check-help");
const fieldsGrid = document.getElementById("copy-fields-grid");
const fieldsStatus = document.getElementById("copy-fields-status");
const okBtn = document.getElementById("copy-ok");

let checks = 0; // the latest dialog's check wins
let shown = null; // the check on screen; null while checking
let startFields = []; // as the server listed them, [] while asked or not known
let answer = () => {};
let running = null; // the open dialog's check, aborted when it closes

// Resolves {name, check, fields} on Copy, null on Cancel or Escape.
export function askCopy(batch, name) {
  const check = ++checks;
  title.textContent = "New draft from " + batch.name;
  nameInput.value = name;
  nameInput.placeholder = batch.name + " (draft)"; // the server's default
  show(null);
  showHelp(false);
  dialog.showModal();
  running = new AbortController();
  loadFields(batch, check, running.signal);
  runCheck(batch, check, running.signal);
  return new Promise((resolve) => {
    answer = resolve;
  });
}

function batchUrl(batch, path) {
  return "api/batches/" + encodeURIComponent(batch.upload_id) + "/" + encodeURIComponent(batch.entry_id) + "/" + path;
}

async function loadFields(batch, check, signal) {
  startFields = [];
  fieldsGrid.replaceChildren();
  fieldsStatus.textContent = "Reading the batch's Excel...";
  fieldsStatus.hidden = false;
  okBtn.disabled = true;
  let fields = null;
  let why = "";
  try {
    const res = await fetch(batchUrl(batch, "start-fields"), { signal });
    if (res.ok) fields = (await res.json()).fields;
    else why = await errorDetail(res);
  } catch (err) {
    why = err.message;
  }
  if (check !== checks || !dialog.open) return;
  okBtn.disabled = false;
  if (!fields) {
    fieldsStatus.textContent = "Could not read them (" + why + "): the draft starts with the batch's values.";
    return;
  }
  startFields = fields;
  fieldsStatus.hidden = true;
  const today = new Date();
  fieldsGrid.replaceChildren(...fields.map((field) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.className = "form-input";
    input.name = field.header;
    input.type = field.header === "Date" && field.editable ? "date" : "text";
    input.value = startValue(field, today);
    input.required = field.editable;
    input.disabled = !field.editable;
    if (!field.editable) input.title = "Kept as in the batch's Excel: its samples differ here";
    label.append(field.header.replace("_", " "), input);
    return label;
  }));
}

async function runCheck(batch, check, signal) {
  let result;
  try {
    const res = await fetch(batchUrl(batch, "check"), { signal });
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
  const entered = Object.fromEntries(
    [...fieldsGrid.querySelectorAll("input:enabled")].map((input) => [input.name, input.value]),
  );
  close({ name: nameInput.value.trim(), check: checkToKeep(shown), fields: fieldsToSend(startFields, entered) });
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
