import { addNote, readNotes } from "../../../../../../../_shared/notes.mjs";
import { privateHead } from "../../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  return readNotes(request, await context.params);
}

export async function POST(request: Request, context: { params: Promise<Selection> }) {
  return addNote(request, await context.params);
}

export const HEAD = privateHead;
