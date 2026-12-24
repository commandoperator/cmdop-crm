import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { webWorkspace } from '../../app/_lib/build-workspace.mjs';

function fixture(t, { replace = true, link = 'instance', next = 'instance' } = {}) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'web-deployment-')));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const instance = join(root, 'solution/crm');
  const roots = {
    instance: join(instance, 'frontend'),
    core: join(instance, 'core/projects/solution/frontend'),
    sibling: join(root, 'solution/crm-copy/frontend'),
  };
  const app = join(roots.core, 'apps/web');
  const profile = join(app, 'node_modules/@reforms-crm/deployment-profiles');
  const profilePackage = join(roots[link], 'packages/deployment-profiles');
  const nextPackage = join(roots[next], 'node_modules/.pnpm/next/node_modules/next');
  for (const dir of [roots.instance, dirname(profile), profilePackage, nextPackage]) {
    mkdirSync(dir, { recursive: true });
  }
  writeFileSync(join(instance, 'crm-instance.json'), JSON.stringify({ replaces: replace ? ['deployment-profiles'] : [] }));
  writeFileSync(join(roots.instance, 'pnpm-workspace.yaml'), 'packages: []');
  writeFileSync(join(profilePackage, 'package.json'), '{"exports":{".":"./index.js"}}');
  writeFileSync(join(profilePackage, 'index.js'), '');
  writeFileSync(join(nextPackage, 'package.json'), '{}');
  symlinkSync(profilePackage, profile, 'dir');
  symlinkSync(nextPackage, join(app, 'node_modules/next'), 'dir');
  return { app, instance, roots };
}

test('a standalone Web app and a container keep the narrow frontend root', t => {
  const { roots } = fixture(t);
  const app = join(roots.sibling, 'apps/web');
  mkdirSync(app, { recursive: true });
  assert.deepEqual(webWorkspace(app), { root: roots.sibling, replacesProfiles: false });
});

test('an installed instance uses its own root even when it keeps the Core profile', t => {
  for (const replace of [true, false]) {
    const { app, instance } = fixture(t, { replace, link: replace ? 'instance' : 'core' });
    assert.deepEqual(webWorkspace(app), { root: instance, replacesProfiles: replace });
  }
});

test('a replacement cannot silently fall back to Core or a sibling instance', t => {
  for (const link of ['core', 'sibling']) {
    const { app } = fixture(t, { link });
    assert.throws(() => webWorkspace(app), /Installed Web profile/);
  }
});

test('an unrequested replacement or a foreign Next installation stops the build', t => {
  assert.throws(() => webWorkspace(fixture(t, { replace: false }).app), /Installed Web profile/);
  for (const next of ['core', 'sibling']) {
    assert.throws(() => webWorkspace(fixture(t, { next }).app), /Install Next/);
  }
});
