import { privateHead, readPrivate, uuid } from "../../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string };
type Settings = {
  tenantId?: unknown; projectId?: unknown; viewerId?: unknown; truncated?: unknown; mailboxes?: unknown;
  muted?: unknown; mutedTruncated?: unknown; viewer?: unknown; review?: unknown; automatic?: unknown;
};
const text = (value: unknown, max: number) => typeof value === "string" && value.length <= max;
const nullableText = (value: unknown, max: number) => value === null || text(value, max);

// read_workspace_mail_settings in Django rejects an empty grant set and caps the page at ten.
const MAILBOX_LIMIT = 10;
const MUTED_LIMIT = 100;

// V2 Settings: the viewer's own mailboxes only. Never a credential, grant id or another member.
function settingsPage(body: Settings | null, tenant: string, project: string) {
  if (body?.tenantId !== tenant || body.projectId !== project || typeof body.viewerId !== "string"
      || !body.viewerId.trim() || body.viewerId.length > 128 || typeof body.truncated !== "boolean"
      || body.review !== "always" || body.automatic !== "off"
      || !Array.isArray(body.mailboxes) || !body.mailboxes.length || body.mailboxes.length > MAILBOX_LIMIT
      || (body.truncated && body.mailboxes.length !== MAILBOX_LIMIT)) return null;
  const viewer = body.viewer as Record<string, unknown> | null;
  if (!viewer || !nullableText(viewer.name, 200) || !nullableText(viewer.email, 254)) return null;
  const mailboxes = [];
  for (const row of body.mailboxes as Record<string, unknown>[]) {
    if (!text(row?.provider, 32) || !nullableText(row.address, 254) || row.read !== true
        || typeof row.send !== "boolean" || (row.sending !== "open" && row.sending !== "stopped")
        || (row.send && row.sending === "stopped")) return null;
    mailboxes.push({ provider: row.provider, address: row.address, read: row.read, send: row.send,
                     sending: row.sending });
  }
  if (!Array.isArray(body.muted) || body.muted.length > MUTED_LIMIT || typeof body.mutedTruncated !== "boolean") return null;
  const muted = [];
  for (const row of body.muted as Record<string, unknown>[]) {
    if (typeof row?.id !== "string" || !uuid.test(row.id) || !text(row.address, 254) || !row.address
        || typeof row.since !== "string" || Number.isNaN(Date.parse(row.since))) return null;
    muted.push({ id: row.id, address: row.address, since: row.since });
  }
  return { tenantId: tenant, projectId: project, viewerId: body.viewerId, truncated: body.truncated, mailboxes, muted, mutedTruncated: body.mutedTruncated,
           viewer: { name: viewer.name, email: viewer.email }, review: "always", automatic: "off" };
}

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/settings/`;
  return readPrivate(request, [tenant, project], path, "Settings", (body: Settings | null) =>
    settingsPage(body, tenant, project));
}

export const HEAD = privateHead;
