import { isNamedPage } from "./cursor-page.mjs";
import { uuid } from "./private-read.mjs";

export const KINDS = new Set(["contact", "company"]);
export const OTHER = { contact: "company", company: "contact" };

const positive = value => Number.isSafeInteger(value) && value >= 1;

// Match the active limits in contacts/channel_values.py. Preserve the stored spelling,
// including a local phone number that Django cannot resolve to an international one.
export function contactChannels(data, contactId) {
  if (data?.contactId !== contactId || !Array.isArray(data.items) || data.items.length > 40
      || typeof data.doNotContact !== "boolean" || typeof data.mayChange !== "boolean"
      || typeof data.mayContactAgain !== "boolean" || (data.mayContactAgain && !data.doNotContact)) return null;
  const items = [];
  const ids = new Set();
  const counts = { email: 0, phone: 0 };
  for (const row of data.items) {
    if (!row || typeof row !== "object") return null;
    const { id, kind, value, resolved, revision } = row;
    if (typeof id !== "string" || !uuid.test(id) || id !== id.toLowerCase() || ids.has(id)
        || !positive(revision) || typeof resolved !== "boolean"
        || typeof value !== "string" || !value || value !== value.trim()
        || /[\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069]/u.test(value)) return null;
    if (kind === "email") {
      const at = value.lastIndexOf("@");
      if (!resolved || at < 1 || at === value.length - 1 || [...value].length > 320) return null;
    } else if (kind === "phone") {
      if (value.length > 64 || !/^\+?[0-9(). -]+$/.test(value) || !/[0-9]/.test(value)) return null;
    } else return null;
    if (++counts[kind] > 20) return null;
    ids.add(id);
    items.push({ id, kind, value, resolved, revision });
  }
  return { contactId, items, doNotContact: data.doNotContact, mayChange: data.mayChange, mayContactAgain: data.mayContactAgain };
}

/** One scoped card with only the published fields, or null when anything is off. */
export function directoryCard(row, kind, extra = false) {
  if (row?.kind !== kind || typeof row.id !== "string" || !uuid.test(row.id) || row.id !== row.id.toLowerCase()
      || typeof row.name !== "string" || !row.name.trim() || [...row.name].length > 255
      || !positive(row.version) || !positive(row.projectVersion)) return null;
  const card = { id: row.id, kind, name: row.name, version: row.version, projectVersion: row.projectVersion };
  if (!extra) return card;
  return positive(row.relationVersion) ? { ...card, relationVersion: row.relationVersion } : null;
}

/** One page of cards by name, or null when anything is off. */
export function directoryPage(body, kind, after) {
  const rows = body?.records;
  if (!isNamedPage(rows, after, body?.nextCursor)) return null;
  const records = [];
  for (const row of rows) {
    const card = directoryCard(row, kind);
    if (!card) return null;
    records.push(card);
  }
  return { records, nextCursor: body?.nextCursor ?? null };
}
