import { forwardSignIn } from '../../../_lib/sign-in-transport.ts';

export const dynamic = 'force-dynamic';
export async function POST(request: Request, context: { params: Promise<{ operation: string[] }> }) {
  return forwardSignIn(request, (await context.params).operation.join('/'), true);
}
