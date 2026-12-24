import { forwardSignIn } from '../../../_lib/sign-in-transport.ts';

export const dynamic = 'force-dynamic';
type Context = { params: Promise<{ operation: string[] }> };
async function accounts(request: Request, context: Context) {
  return forwardSignIn(request, (await context.params).operation.join('/'));
}
export const GET = accounts;
export const POST = accounts;
export const HEAD = () => new Response(null, { status: 405 });
