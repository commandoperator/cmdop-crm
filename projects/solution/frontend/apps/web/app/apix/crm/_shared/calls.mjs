// Calls (staff side): fixed paths, answers rebuilt field by field. Django owns the rights, the link and the token. Closed unless the deployment switched calls on.
import { privateHead, readPrivate, uuid } from "./private-read.mjs";
import { writePrivate } from "./private-write.mjs";

const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
export const callsOn = () => process.env.CRM_WEB_CALLS_HOST === "enabled";
const only = act => callsOn() ? act() : Response.json({ detail: "Not found." }, { status: 404, headers });

const id = value => typeof value === "string" && uuid.test(value) && value === value.toLowerCase();
const text = (value, max) => typeof value === "string" && [...value].length <= max;
const maybeText = (value, max) => value === null || text(value, max);
const date = value => typeof value === "string" && !Number.isNaN(Date.parse(value));
const maybe = check => value => value === null || check(value);
const count = value => Number.isSafeInteger(value) && value >= 0;
// The guest's link: https, the page of a call and Django's own alphabet; nothing else reaches the clipboard.
export const link = value => typeof value === "string" && /^https:\/\/[a-z0-9.-]+\/j\/[a-km-np-z2-9]{12}$/.test(value);
const media = value => typeof value === "string" && /^wss:\/\/[a-z0-9.-]+$/.test(value);
const token = value => typeof value === "string" && value.length <= 4096 && /^[\w-]+\.[\w-]+\.[\w-]+$/.test(value);
const QUEUES = ["live", "follow-up", "all"];

export function accessBody(body) {
  return typeof body?.available === "boolean" && typeof body.canUse === "boolean" ? { available: body.available, canUse: body.canUse } : null;
}
const row = r => id(r?.roomId) && text(r.title, 200) && ["open", "closed"].includes(r.state) && typeof r.recorded === "boolean" && typeof r.personal === "boolean"
  && date(r.createdAt) && maybe(date)(r.closedAt) && count(r.seats) && count(r.unlinkedGuests) && Array.isArray(r.people) && r.people.length <= 3 && r.people.every(n => text(n, 255));
export function listBody(body) {
  if (!QUEUES.includes(body?.queue) || !Array.isArray(body.calls) || body.calls.length > 50 || !body.calls.every(row) || !maybe(id)(body.nextCursor)) return null;
  return { queue: body.queue, nextCursor: body.nextCursor, calls: body.calls.map(({ roomId, title, state, recorded, personal, createdAt, closedAt, seats, unlinkedGuests, people }) =>
    ({ roomId, title, state, recorded, personal, createdAt, closedAt, seats, unlinkedGuests, people: [...people] })) };
}
const seat = s => id(s?.seatId) && ["host", "guest"].includes(s.role) && ["staff", "client", "linked", "guest"].includes(s.kind) && text(s.name, 255) && maybeText(s.email, 254)
  && maybeText(s.phone, 32) && maybe(id)(s.contactId) && maybe(date)(s.joinedAt) && Array.isArray(s.suggestions) && s.suggestions.length <= 20
  && s.suggestions.every(x => id(x?.contactId) && text(x.name, 255));
export function detailBody(body, room) {
  const personal = body?.personal;
  if (body?.roomId !== room || !text(body.title, 200) || !["open", "closed"].includes(body.state) || typeof body.recorded !== "boolean" || typeof body.linkEnabled !== "boolean"
    || !maybe(link)(body.joinUrl) || !date(body.createdAt) || !maybe(date)(body.closedAt) || !Array.isArray(body.seats) || body.seats.length > 60 || !body.seats.every(seat)
    || !(personal === null || (id(personal?.contactId) && text(personal.name, 255) && date(personal.expiresAt)))) return null;
  return { roomId: room, title: body.title, state: body.state, recorded: body.recorded, linkEnabled: body.linkEnabled, joinUrl: body.joinUrl,
    personal: personal && { contactId: personal.contactId, name: personal.name, expiresAt: personal.expiresAt }, createdAt: body.createdAt, closedAt: body.closedAt,
    seats: body.seats.map(({ seatId, role, kind, name, email, phone, contactId, suggestions, joinedAt }) => ({ seatId, role, kind, name, email, phone, contactId, joinedAt,
      suggestions: suggestions.map(x => ({ contactId: x.contactId, name: x.name })) })) };
}
export function startedBody(body) {
  return id(body?.roomId) && link(body.joinUrl) && body.joinUrl.endsWith(`/j/${body.slug}`) && body.personal === true && date(body.personalExpiresAt) && body.recorded === false
    ? { roomId: body.roomId, slug: body.slug, joinUrl: body.joinUrl, personal: true, personalExpiresAt: body.personalExpiresAt, recorded: false } : null;
}
export function enteredBody(body) {
  return body?.state === "joined" && token(body.token) && media(body.serverUrl) && typeof body.identity === "string" && /^[\w:-]{1,128}$/.test(body.identity)
    ? { state: "joined", token: body.token, serverUrl: body.serverUrl, identity: body.identity } : null;
}

const place = params => {
  const [tenant, project, room] = [params.tenant_id, params.project_id, params.room_id].map(x => x?.toLowerCase());
  return { room, ids: [tenant, project, ...(room === undefined ? [] : [room])], base: `/apix/crm/tenants/${tenant}/projects/${project}/calls/` };
};
const signed = { signedStages: true };
const read = (request, params, tail, project, query) => only(() => {
  const at = place(params);
  return readPrivate(request, at.ids, at.base + tail(at), "Calls", body => project(body, at.room), query);
});
const write = (request, params, tail, fields, project) => only(() => {
  const at = place(params);
  return writePrivate(request, at.ids, at.base + tail(at), "Calls", fields, "This person asked not to be contacted.", project, signed);
});

export const readAccess = (request, params) => read(request, params, () => "access/", accessBody);
export const readList = (request, params) => read(request, params, () => "list/", listBody, { after: true, choices: { queue: QUEUES } });
export const readDetail = (request, params) => read(request, params, at => `rooms/${at.room}/`, detailBody);
// A personal link for one person, and never a recording: the two things this page offers.
export const startCall = (request, params) => write(request, params, () => "rooms/", ["title:text", "contactId", "recorded:no"], startedBody);
export const enterCall = (request, params) => write(request, params, at => `rooms/${at.room}/enter/`, [], enteredBody);
export const endCall = (request, params) => write(request, params, at => `rooms/${at.room}/close/`, [], body => typeof body?.closed === "boolean" ? { closed: body.closed } : null);
/** The invited person changed the device: the next one that opens the link takes the seat. */
export const releaseSeat = (request, params) => write(request, params, at => `rooms/${at.room}/release-seat/`, [], body => typeof body?.released === "boolean" ? { released: body.released } : null);
export { privateHead };
