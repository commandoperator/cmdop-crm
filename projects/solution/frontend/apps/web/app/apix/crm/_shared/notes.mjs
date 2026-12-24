import { readPrivate, uuid } from "./private-read.mjs";
import { writePrivate } from "./private-write.mjs";

const KINDS = new Set(["contact", "company", "lead", "deal"]);
const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
const missing = () => Response.json({ detail: "Not found." }, { status: 404, headers });

/** Django's answer rebuilt: only the published fields, for the record asked about. Null when anything is off. */
export function notesPage(data, kind, record) {
  if (data?.kind !== kind || data.recordId !== record || !Array.isArray(data.items) || data.items.length > 100
      || typeof data.truncated !== "boolean" || typeof data.mayChange !== "boolean") return null;
  const items = [];
  const ids = new Set();
  for (const row of data.items) {
    if (!row || typeof row !== "object") return null;
    const { id, text, author, mine, createdAt } = row;
    if (typeof id !== "string" || !uuid.test(id) || id !== id.toLowerCase() || ids.has(id) || typeof mine !== "boolean"
        || typeof text !== "string" || !text.trim() || [...text].length > 4000 || typeof author !== "string" || author.length > 310
        || typeof createdAt !== "string" || !Number.isFinite(Date.parse(createdAt))) return null;
    ids.add(id);
    items.push({ id, text, author, mine, createdAt });
  }
  return { kind, recordId: record, items, truncated: data.truncated, mayChange: data.mayChange };
}

const place = params => {
  const [tenant, project, record] = [params.tenant_id, params.project_id, params.record_id].map(id => id.toLowerCase());
  return { ids: [tenant, project, record], record, kind: params.kind, path: `/apix/crm/tenants/${tenant}/projects/${project}/notes/${params.kind}/${record}/` };
};

/** The notes beside one contact, company, lead or deal. Django checks the right to that record on every call. */
export function readNotes(request, params) {
  if (!KINDS.has(params.kind)) return missing();
  const { ids, path, kind, record } = place(params);
  return readPrivate(request, ids, path, "Notes", body => notesPage(body, kind, record));
}

export function addNote(request, params) {
  if (!KINDS.has(params.kind)) return missing();
  const { ids, path, kind, record } = place(params);
  return writePrivate(request, ids, path, "Notes", ["commandId", "text:text"], "This request was already used for something else.",
    result => notesPage(result, kind, record), { signedStages: true, maxBytes: 20480, invalid: "This note cannot be saved." });
}

/** Take one note off, or bring it back. The answer must show it gone or there. */
export function changeNote(request, params) {
  if (!KINDS.has(params.kind)) return missing();
  const { ids, path, kind, record } = place(params);
  const note = params.note_id.toLowerCase();
  return writePrivate(request, [...ids, note], `${path}${note}/presence/`, "Notes", ["present:flag"], "This note changed.", (result, sent) => {
    const page = notesPage(result, kind, record);
    const there = page?.items.some(item => item.id === note);
    return page && (there === sent.present || (sent.present && page.truncated)) ? page : null;
  }, { signedStages: true });
}
