import { changeNote } from "../../../../../../../../../_shared/notes.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string; note_id: string };

export async function POST(request: Request, context: { params: Promise<Selection> }) {
  return changeNote(request, await context.params);
}
