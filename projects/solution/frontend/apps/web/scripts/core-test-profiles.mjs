// Only the Core reference suite runs with this preload. Its assertions cover both
// built-in profiles even when pnpm links Web to a single external deployment.
// The deployment suite, tsc, Next and the server use the real workspace link.
import { registerHooks } from 'node:module';
import { webWorkspace } from '../app/_lib/build-workspace.mjs';

if (webWorkspace(import.meta.dirname + '/..').replacesProfiles) {
  const reference = new URL('../../../packages/deployment-profiles/src/index.ts', import.meta.url);
  registerHooks({
    resolve(specifier, context, nextResolve) {
      return nextResolve(specifier === '@reforms-crm/deployment-profiles' ? reference.href : specifier, context);
    },
  });
}
