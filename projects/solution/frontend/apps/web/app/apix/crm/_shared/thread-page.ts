export type Page = { tenantId?: unknown; projectId?: unknown; viewerId?: unknown; threads?: unknown; truncated?: unknown };
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const queues = new Set(["reply", "waiting", "done", "automatic", "archived", "muted", "snoozed"]);
const text = (value: unknown, max: number) => typeof value === "string" && value.length <= max;
const nullableText = (value: unknown, max: number) => value === null || text(value, max);

// Only the stored summary fields pass: never a message body. `contactId` is the sender's person in this project.
export function threadPage(body: Page | null, tenant: string, project: string) {
  if (body?.tenantId !== tenant || body.projectId !== project || typeof body.viewerId !== "string"
      || !body.viewerId.trim() || body.viewerId.length > 128 || typeof body.truncated !== "boolean"
      || !Array.isArray(body.threads) || body.threads.length > 200) return null;
  const threads = [];
  for (const row of body.threads as Record<string, unknown>[]) {
    if (typeof row?.sourceId !== "string" || !uuid.test(row.sourceId) || !nullableText(row.senderName, 200)
        || !nullableText(row.senderEmail, 254) || !text(row.subject, 240) || !text(row.snippet, 200)
        || typeof row.latestMessageAt !== "string" || Number.isNaN(Date.parse(row.latestMessageAt))
        || !Number.isInteger(row.messageCount) || (row.messageCount as number) < 1
        || typeof row.unread !== "boolean" || !queues.has(row.queue as string)
        || !(row.wakeOn === null || (typeof row.wakeOn === "string" && /^\d{4}-\d{2}-\d{2}$/.test(row.wakeOn)))
        || (row.queue === "snoozed" && row.wakeOn === null) || !nullableText(row.brand, 40)
        || !(row.contactId === null || (typeof row.contactId === "string" && uuid.test(row.contactId)))) return null;
    threads.push({ sourceId: row.sourceId, senderName: row.senderName, senderEmail: row.senderEmail,
                   subject: row.subject, snippet: row.snippet, latestMessageAt: row.latestMessageAt,
                   messageCount: row.messageCount, unread: row.unread, contactId: row.contactId, queue: row.queue, wakeOn: row.wakeOn, brand: row.brand });
  }
  return { tenantId: tenant, projectId: project, viewerId: body.viewerId, threads, truncated: body.truncated };
}
