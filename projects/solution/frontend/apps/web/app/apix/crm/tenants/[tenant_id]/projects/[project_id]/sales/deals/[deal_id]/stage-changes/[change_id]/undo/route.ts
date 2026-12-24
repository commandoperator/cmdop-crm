import { dealMove } from "../../../../../../../../../../_shared/deal-moves.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; deal_id: string; change_id: string; };

export async function POST(request: Request, context: { params: Promise<Selection> }) {
  return dealMove(request, await context.params, "undo");
}
