// Duplicates of one person: fixed paths, answers rebuilt field by field. Django owns the rights and the merge itself.
import { privateHead, readPrivate, uuid } from "./private-read.mjs";
import { writePrivate } from "./private-write.mjs";

const LIMIT = 20;
const text = (value, max = 320) => typeof value === "string" && value.trim() !== "" && [...value].length <= max;
const id = value => typeof value === "string" && uuid.test(value) && value === value.toLowerCase();
const count = value => Number.isSafeInteger(value) && value >= 0;
const list = (value, check, max = LIMIT) => Array.isArray(value) && value.length <= max && value.every(check);

export function duplicatesPage(body, contact) {
  if (body?.contactId !== contact || typeof body.mayMerge !== "boolean" || !list(body.people, row => id(row?.id) && row.id !== contact && text(row.name)
      && list(row.shared, x => ["email", "phone", "name"].includes(x?.kind) && text(x.value), 60) && row.shared.length > 0)
    || !list(body.merges, row => Number.isSafeInteger(row?.id) && row.id >= 1 && id(row.mergedId) && text(row.mergedName)
      && typeof row.at === "string" && !Number.isNaN(Date.parse(row.at)) && ["ready", "undone", "changed", "not_allowed"].includes(row.undo))) return null;
  return { contactId: contact, mayMerge: body.mayMerge,
    people: body.people.map(row => ({ id: row.id, name: row.name, shared: row.shared.map(x => ({ kind: x.kind, value: x.value })) })),
    merges: body.merges.map(row => ({ id: row.id, mergedId: row.mergedId, mergedName: row.mergedName, at: row.at, undo: row.undo })) };
}

function side(row, expected) {
  if (row?.id !== expected || !text(row.name) || typeof row.doNotContact !== "boolean" || !["emails", "phones", "companies"].every(key => list(row[key], x => text(x)))) return null;
  return { id: expected, name: row.name, emails: [...row.emails], phones: [...row.phones], companies: [...row.companies], doNotContact: row.doNotContact };
}
export function mergeReview(body, survivorId, mergedId) {
  const survivor = side(body?.survivor, survivorId), merged = side(body?.merged, mergedId);
  if (!survivor || !merged || !["deals", "leads", "notes", "otherProjects"].every(key => count(body[key]))
    || !["none", "do_not_contact", "other_project", "not_allowed"].includes(body.blocked)) return null;
  return { survivor, merged, deals: body.deals, leads: body.leads, notes: body.notes, otherProjects: body.otherProjects, blocked: body.blocked };
}

const place = params => {
  const [tenant, project, record, other] = [params.tenant_id, params.project_id, params.record_id, params.other_id].map(x => x?.toLowerCase());
  return { ids: [tenant, project, record, ...(other === undefined ? [] : [other])], record, other,
    base: `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${record}/` };
};
const onlyPeople = (params, act) => params.kind === "contact" ? act(place(params))
  : Response.json({ detail: "Not found." }, { status: 404, headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
const state = (undone, at) => result => result?.survivorId === at.record && result.mergedId === at.other && result.undone === undone
  ? { survivorId: at.record, mergedId: at.other, undone } : null;
const refusals = { signedStages: true, inUse: { do_not_contact: "The other person asked not to be contacted, and this one did not." } };
const CONFLICT = "Something changed since. Look at both people again.";

export const readDuplicates = (request, params) => onlyPeople(params, at =>
  readPrivate(request, at.ids, at.base + "duplicates/", "People", body => duplicatesPage(body, at.record)));
export const readMergeReview = (request, params) => onlyPeople(params, at =>
  readPrivate(request, at.ids, `${at.base}merge/${at.other}/`, "People", body => mergeReview(body, at.record, at.other)));
export const mergePeople = (request, params) => onlyPeople(params, at =>
  writePrivate(request, at.ids, `${at.base}merge/${at.other}/`, "People", ["commandId"], CONFLICT, state(false, at), refusals));
export const undoMerge = (request, params) => onlyPeople(params, at =>
  writePrivate(request, at.ids, `${at.base}merge/${at.other}/undo/`, "People", ["undo:flag"], CONFLICT, state(true, at), refusals));
export { privateHead };
