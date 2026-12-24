import { privateHead, readPrivate } from "../../../../../../../../_shared/private-read.mjs";
import { repliesOn } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };
type Thread = { mayReply?: unknown; sourceId?: unknown; state?: unknown; messages?: unknown; truncated?: unknown };
const text = (value: unknown, max: number) => typeof value === "string" && value.length <= max;
const nullableText = (value: unknown, max: number) => value === null || text(value, max);

const REF = /^[A-Za-z0-9_\-:.]{1,1024}$/;
const control = /[\u0000-\u001f\u007f]/;

// The files a message carries, rebuilt field by field. An older Django without `files` gives [].
function liveFiles(value: unknown) {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length > 100) return null;
  const files = [];
  for (const f of value as Record<string, unknown>[]) {
    if (typeof f?.ref !== "string" || !REF.test(f.ref) || !text(f.name, 120) || !(f.name as string).trim()
        || control.test(f.name as string) || typeof f.named !== "boolean" || !Number.isSafeInteger(f.size)
        || (f.size as number) < 0 || !text(f.kind, 32) || typeof f.tooLarge !== "boolean") return null;
    files.push({ ref: f.ref, name: f.name, named: f.named, size: f.size, kind: f.kind, tooLarge: f.tooLarge });
  }
  return files;
}

// The live read: plain-text bodies only, as Django renders them.
function liveThread(body: Thread | null, source: string) {
  if (body?.sourceId !== source || typeof body.truncated !== "boolean" || !Array.isArray(body.messages)
      || body.messages.length > 20) return null;
  if (body.state !== "ready" && body.state !== "busy" && body.state !== "unavailable") return null;
  const messages = [];
  for (const row of body.messages as Record<string, unknown>[]) {
    if (!nullableText(row?.authorName, 200) || !nullableText(row.author, 254) || !text(row.body, 16000)
        || typeof row.receivedAt !== "string" || Number.isNaN(Date.parse(row.receivedAt))
        || typeof row.bodyTruncated !== "boolean" || !Number.isInteger(row.attachments)) return null;
    const files = liveFiles(row.files);
    if (!files) return null;
    messages.push({ authorName: row.authorName, author: row.author, receivedAt: row.receivedAt, body: row.body,
                    bodyTruncated: row.bodyTruncated, attachments: row.attachments, files });
  }
  return { sourceId: source, state: body.state, messages, truncated: body.truncated, mayReply: repliesOn() && body.mayReply === true };
}

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const source = params.source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/`;
  return readPrivate(request, [tenant, project, source], path, "Mail", (body: Thread | null) =>
    liveThread(body, source), { timeoutMs: 15000 });
}

export const HEAD = privateHead;
