import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

// CRM V2 styles, one file per subsystem. The rules below carry
// the layout: no typecheck reaches CSS, so a split or a cleanup that drops one would pass every other gate.
const STYLES = join(import.meta.dirname, '../../../../packages/crm-ui/src/v2/styles');
const ENTRY = readFileSync(join(STYLES, 'index.css'), 'utf8');
const files = [...ENTRY.matchAll(/@import "\.\/([^"]+)"/g)].map(([, path]) => path);
// Rules only: comments name other layers when they explain a choice.
const sheet = (name) => readFileSync(join(STYLES, name), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const CSS = files.map(sheet).join('\n');

test('the entry declares the Tailwind layer order before any V2 sheet, even when a section loads V2 first', () => {
  assert.ok(files.length >= 8, `imports: ${files.join(', ')}`);
  assert.ok(CSS.length > 4000, 'the imports resolved to almost nothing');
  const entry = sheet('index.css').trim();
  const order = '@layer properties, theme, base, components, utilities;';
  assert.ok(entry.startsWith(order), 'the first CSS chunk fixes layer precedence');
  assert.equal(entry.slice(order.length).replace(/@import "[^"]+";/g, '').trim(), '', 'only imports follow the layer order');
});

test('layers: resets in base, the rest in utilities.v2', () => {
  assert.match(sheet('resets.css'), /^@layer base \{/m);
  assert.doesNotMatch(sheet('resets.css'), /utilities/);
  for (const name of files.filter((file) => file !== 'resets.css')) {
    assert.match(sheet(name), /^@layer utilities\.v2 \{/m, name);
    assert.doesNotMatch(sheet(name), /@layer (components|base)\b/, name);
  }
});

test('the window: phone steps see through a page wrapper; records columns; hidden inspector', () => {
  const window = sheet('window.css');
  for (const rule of [
    '.v2-desk > :not(.v2-columns), .v2-desk > .v2-columns > * { display: none; }',
    '.v2-desk[data-phone-view="queues"] > .v2-sidebar,',
    '.v2-desk[data-phone-view="list"] > .v2-columns > .v2-list,',
    '.v2-desk[data-phone-view="detail"] > .v2-columns > .v2-reader { display: flex; }',
    '.v2-layout-records { --v2-columns:',
    '.v2-layout-mail:has(> .v2-inspector[hidden], > .v2-columns > .v2-inspector[hidden])',
  ]) assert.ok(window.includes(rule), rule);
  // A `:is()` holding a child combinator never matches through the wrapper (the phone list went blank).
  assert.doesNotMatch(window, /:is\([^)]*>/);
});

test('list and sidebar rules that must stay', () => {
  const list = sheet('list.css');
  assert.match(list, /\.v2-row\[aria-current="true"\] \{ background: color-mix\(in oklab, var\(--selection, var\(--primary\)\) 10%, transparent\)/);
  assert.match(list, /\.v2-pane > \.v2-list-head \{ padding: 12px 16px 10px; border: 0; height: auto; flex-wrap: wrap; \}/);
  // Settings without a band is ui-core's footerDivider={false}; no local footer padding or border survives.
  assert.doesNotMatch(sheet('sidebar.css'), /ul\.mac-source-footer \{ padding/);
  const sidebar = readFileSync(join(STYLES, '../workspace-sidebar.tsx'), 'utf8');
  assert.match(sidebar, /footerDivider=\{false\}/);
});

test('columns are CRM-owned and reach panes through a page wrapper', () => {
  const columns = sheet('columns.css');
  for (const rule of [
    '.v2-split > :not(.v2-columns), .v2-split > .v2-columns > * { min-width: 0; min-height: 0; overflow: auto;',
    '.v2-split > * + :not(.v2-columns), .v2-split > * + .v2-columns > * { border-left: 1px solid var(--border); }',
    '.v2-split > :is(.v2-pane, .mac-source), .v2-split > .v2-columns > .v2-pane { overflow: hidden; }',
    '.v2-pane > .mac-toolbar { height: var(--mac-toolbar-height, 52px);',
  ]) assert.ok(columns.includes(rule), rule);
});

test('nothing imports the macOS kit parts that moved to CRM', async () => {
  const { existsSync, readdirSync, statSync } = await import('node:fs');
  const roots = ['../../../../packages/crm-ui/src', '../../app', '../../../storybook/stories'].map((path) => join(import.meta.dirname, path));
  const moved = /\b(SplitView|PaneScroll|Pane|MessageList|MessageRow|ComposeFields|ComposeField|FormatBar|ComposeBody)\b/;
  const offenders = [];
  const walk = (dir) => {
    if (!existsSync(dir)) return; // the public Core ships without its stories
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) { if (name !== 'node_modules') walk(path); continue; }
      if (!/\.(tsx?|mjs)$/.test(name)) continue;
      for (const [, names] of readFileSync(path, 'utf8').matchAll(/import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*['"]@djangocfg\/ui-core[^'"]*['"]/g)) {
        if (moved.test(names)) offenders.push(path);
      }
    }
  };
  roots.forEach(walk);
  assert.deepEqual(offenders, []);
});

test('phone list heads: Back, the large title, then search, over the column bar rule', () => {
  const list = sheet('list.css');
  // columns.css keeps `.v2-pane > .mac-toolbar` on one 52px line; the phone head must name the same path to wrap.
  assert.match(list, /\.v2-pane > \.v2-list-head \{[^}]*height: auto;[^}]*flex-wrap: wrap;/);
  assert.match(list, /\.v2-list-head > \* \{ order: 2; \}/);
  assert.match(list, /\.v2-list-head > \.v2-phone-back \{ order: 0; \}/);
  assert.match(list, /\.v2-list-head \.mac-toolbar-title \{ flex-basis: 100%; order: 1; \}/);
});
