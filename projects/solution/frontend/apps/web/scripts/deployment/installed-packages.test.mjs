/** The checks must run on the packages the lockfile names, not on an older install left in node_modules. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

test('installed @djangocfg packages are the pinned ones', () => {
  const read = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
  const pinned = Object.entries(read('../../package.json').dependencies).filter(([name]) => name.startsWith('@djangocfg/'));
  assert(pinned.length > 0);
  for (const [name, version] of pinned)
    assert.equal(read(`../../node_modules/${name}/package.json`).version, version, `${name}: run pnpm install --frozen-lockfile`);
});
