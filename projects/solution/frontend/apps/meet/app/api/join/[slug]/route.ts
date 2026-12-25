import { forwardJoin } from '../../../_lib/join';
import { meetSettings } from '../../../_lib/settings';

export const dynamic = 'force-dynamic';

export async function POST(request: Request, { params }: { params: Promise<{ slug: string }> }) {
  return forwardJoin(request, (await params).slug, meetSettings());
}
