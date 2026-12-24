// conversation-files U2: the host opens a file by its kind, with a type it sets itself.
import assert from 'node:assert/strict';
import test from 'node:test';
import { openAttachment, openByLink, problemFor, saveName } from '../../app/_lib/attachment-open.ts';

function deps(response, { tab = true } = {}) {
  const seen = { blobs: [], tabs: [], saved: [], requests: [] };
  return {
    seen,
    deps: {
      fetch: async (url, init) => { seen.requests.push({ url, init }); if (response instanceof Error) throw response; return response(); },
      createUrl: (blob) => { seen.blobs.push(blob); return `blob:x/${seen.blobs.length}`; },
      openTab: (url) => { seen.tabs.push(url); return tab; },
      save: (url, name) => seen.saved.push([url, name]),
      maxBytes: 100,
    },
  };
}
const ok = (type = 'text/html') => () => new Response('<script>alert(1)</script>', { status: 200, headers: { 'Content-Type': type } });
const image = { id: 'a', name: 'garden.jpg', size: '1 MB', type: 'image/jpeg', inline: true };
const pdf = { id: 'b', name: 'contract.pdf', size: '1 MB', type: 'application/pdf' };
const html = { id: 'c', name: '../../evil.html', size: '1 KB', type: 'text/html' };

test('an image previews in place; the bearer goes with the fetch, cookies do not', async () => {
  const { seen, deps: d } = deps(ok('image/jpeg'));
  assert.deepEqual(await openAttachment(image, '/apix/f', 'tok', d), { kind: 'preview', src: 'blob:x/1', name: 'garden.jpg' });
  assert.equal(seen.blobs[0].type, 'image/jpeg');
  assert.equal(seen.requests[0].init.headers.Authorization, 'Bearer tok');
  assert.equal(seen.requests[0].init.credentials, 'omit');
});

test('a PDF opens in a tab as a PDF; blocked tab falls back to saving', async () => {
  const opened = deps(ok());
  assert.deepEqual(await openAttachment(pdf, '/f', 't', opened.deps), { kind: 'opened', src: 'blob:x/1' });
  assert.equal(opened.seen.blobs[0].type, 'application/pdf');
  assert.equal(opened.seen.tabs.length, 1);
  const blocked = deps(ok(), { tab: false });
  await openAttachment(pdf, '/f', 't', blocked.deps);
  assert.deepEqual(blocked.seen.saved, [['blob:x/1', 'contract.pdf']]);
});

test('anything else downloads as bytes that never render, under a clean name', async () => {
  const { seen, deps: d } = deps(ok('text/html'));
  await openAttachment(html, '/f', 't', d);
  assert.equal(seen.blobs[0].type, 'application/octet-stream');
  assert.deepEqual(seen.saved, [['blob:x/1', 'evil.html']]);
  assert.equal(seen.tabs.length, 0);
  // An image the server did not allow inline is just a download too.
  const plain = deps(ok('image/svg+xml'));
  await openAttachment({ ...image, type: 'image/svg+xml' }, '/f', 't', plain.deps);
  assert.equal(plain.seen.blobs[0].type, 'application/octet-stream');
});

test('gateway answers become plain problems', async () => {
  for (const [status, expected] of [[403, { kind: 'problem', problem: 'denied' }], [404, { kind: 'problem', problem: 'gone' }],
    [413, { kind: 'problem', problem: 'too-large' }], [503, { kind: 'problem', problem: 'busy' }], [401, { kind: 'signin' }]]) {
    const { deps: d } = deps(() => new Response('', { status }));
    assert.deepEqual(await openAttachment(image, '/f', 't', d), expected, String(status));
  }
  assert.deepEqual(await openAttachment(image, '/f', 't', deps(new TypeError('offline')).deps), { kind: 'problem', problem: 'busy' });
  const big = deps(() => new Response(new Uint8Array(101), { status: 200 }));
  assert.deepEqual(await openAttachment(image, '/f', 't', big.deps), { kind: 'problem', problem: 'too-large' });
  assert.equal(problemFor(429), 'busy');
});

test('save names lose paths and control characters', () => {
  assert.equal(saveName('../a/b\\c.txt'), 'abc.txt');
  assert.equal(saveName('\u0000'), 'attachment');
  assert.equal(saveName('.hidden'), 'hidden');
});

// Through a one-use link on the files origin; no bytes and no bearer pass our origin.
function linkDeps(answer, { tab = true } = {}) {
  const seen = { tabs: [], saved: [] };
  return { seen, deps: {
    getLink: async () => { if (answer instanceof Error) throw answer; return answer; },
    openTab: (url) => { seen.tabs.push(url); return tab; },
    save: (url, name) => seen.saved.push([url, name]),
  } };
}
const link = { status: 200, url: 'https://files.example.test/f/token' };

test('by link: a listed image previews from the link, a PDF goes to the opened tab, the rest downloads', async () => {
  const listed = { id: 'i', name: 'garden.jpg', size: '1 MB', type: 'image/*', inline: true };
  assert.deepEqual(await openByLink(listed, linkDeps(link).deps), { kind: 'preview', src: link.url, name: 'garden.jpg' });
  const p = linkDeps(link);
  assert.deepEqual(await openByLink(pdf, p.deps), { kind: 'opened', src: link.url });
  assert.deepEqual([p.seen.tabs, p.seen.saved], [[link.url], []]);
  const blocked = linkDeps(link, { tab: false });
  await openByLink(pdf, blocked.deps);
  assert.deepEqual(blocked.seen.saved, [[link.url, 'contract.pdf']]);
  const h = linkDeps(link, { tab: false });
  await openByLink(html, h.deps);
  assert.deepEqual(h.seen.saved, [[link.url, 'evil.html']]);
});

test('by link: refusals in plain words, 401 to sign-in, a failed request is busy', async () => {
  for (const [status, expected] of [[403, 'denied'], [404, 'gone'], [503, 'busy'], [200, 'busy']]) {
    assert.deepEqual(await openByLink(pdf, linkDeps({ status }).deps), { kind: 'problem', problem: expected });
  }
  assert.deepEqual(await openByLink(pdf, linkDeps({ status: 401 }).deps), { kind: 'signin' });
  assert.deepEqual(await openByLink(pdf, linkDeps(new Error('x')).deps), { kind: 'problem', problem: 'busy' });
});

test('leaving the conversation drops late file links before preview, navigation or download', async () => {
  for (const file of [pdf, html, { ...pdf, type: 'image/png', inline: true }]) {
    const controller = new AbortController();
    const pending = Promise.withResolvers();
    const { seen, deps } = linkDeps(pending.promise, { tab: false });
    const opening = openByLink(file, { ...deps, signal: controller.signal });
    controller.abort();
    pending.resolve(link);
    assert.equal((await opening).kind, 'problem');
    assert.deepEqual(seen, { tabs: [], saved: [] });
  }
});
