import { relayFile } from "../../_shared/files-relay.mjs";

export const dynamic = "force-dynamic";

// For the files origin only: relays a one-use link to Django with the service secret.
export async function GET(request: Request, context: { params: Promise<{ token: string }> }) {
  const { token } = await context.params;
  return relayFile(request, token);
}
