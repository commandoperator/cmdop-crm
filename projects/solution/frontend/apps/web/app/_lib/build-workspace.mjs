// Next's compiler and file tracer must see the same pnpm workspace.
import { existsSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

export function webWorkspace(appDir) {
  const app = realpathSync(appDir);
  const frontend = path.resolve(app, '../..');
  const instance = path.resolve(frontend, '../../../..');
  const manifest = path.join(instance, 'crm-instance.json');
  // Standalone checkout, Docker and the private replay keep their own frontend root.
  if (frontend !== path.join(instance, 'core/projects/solution/frontend') || !existsSync(manifest)) {
    return { root: frontend, replacesProfiles: false };
  }

  const outer = path.join(instance, 'frontend');
  if (!statSync(path.join(outer, 'pnpm-workspace.yaml')).isFile()) {
    throw new Error('Generate the CRM instance workspace before building Web');
  }
  const { replaces = [] } = JSON.parse(readFileSync(manifest, 'utf8'));
  if (!Array.isArray(replaces)) throw new Error('Invalid CRM instance replacements');
  const replacesProfiles = replaces.includes('deployment-profiles');
  const profiles = path.join(replacesProfiles ? outer : frontend, 'packages/deployment-profiles');
  const fromWeb = createRequire(path.join(app, 'package.json'));
  const resolved = specifier => realpathSync(fromWeb.resolve(specifier));
  if (!resolved('next/package.json').startsWith(path.join(outer, 'node_modules') + path.sep)) {
    throw new Error('Install Next from the CRM instance frontend workspace');
  }
  if (!resolved('@reforms-crm/deployment-profiles').startsWith(profiles + path.sep)) {
    throw new Error('Installed Web profile does not match crm-instance.json');
  }
  return { root: instance, replacesProfiles };
}
