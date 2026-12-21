// The fields a new draft starts with (Date, Project_Name, Batch, Subbatch):
// what the dialog fills in, and what is sent.

// A date field shows the day as the browser's date picker wants it
// ("2026-12-21"); the sheet holds it as 20261221.
export function pickerDay(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
}

export function sheetDay(picked) {
  return picked.replaceAll("-", "");
}

// What the field shows first: the batch's value, today for the date. A
// field that can't be changed shows the batch's values, as they are.
export function startValue(field, today) {
  if (!field.editable) return field.values.map((v) => v || "empty").join(", ");
  return field.header === "Date" ? pickerDay(today) : field.values[0];
}

// {header: value} for the fields changed from the batch's values
export function fieldsToSend(fields, entered) {
  const sent = {};
  for (const field of fields) {
    if (!field.editable || !(field.header in entered)) continue;
    const raw = entered[field.header].trim();
    const value = field.header === "Date" ? sheetDay(raw) : raw;
    if (value !== field.values[0]) sent[field.header] = value;
  }
  return sent;
}
