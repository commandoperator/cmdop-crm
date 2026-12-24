import assert from 'node:assert/strict';
import test from 'node:test';
import { morningBrief } from '../../app/_workspace/morning-brief.ts';
import { crmPaths, savedWorkspacePath } from '../../app/_lib/routes.ts';
import { composeNav, placeFromLocation } from '../../app/_lib/nav/compose.ts';
import { navModules } from '../../app/_lib/nav/modules.ts';
import { realtyNav } from '../../../../profiles/realty/nav.ts';
import { saasNav } from '../../../../profiles/saas/nav.ts';
import { coreNav } from '../../../../profiles/core/nav.ts';

const project = '11111111-1111-4111-8111-111111111111';
const uuid = n => '22222222-2222-4222-8222-' + String(n).padStart(12, '0');
const mail = { id: 'mail', kinds: ['reply', 'waiting'], coverage: 'complete', truncated: false };
const deals = { id: 'deals', kinds: ['followup'], coverage: 'complete', truncated: false };
const today = '2026-12-21';
const email = (n, dueOn, kind = 'reply') => ({
  kind, id: 'mail:' + uuid(n), sourceId: 'mail', contactName: 'Sender ' + n, dueOn,
});
const followup = (n, dueOn) => ({
  kind: 'followup', id: 'deals:' + uuid(n), sourceId: 'deals', dealName: 'Home ' + n, dealId: uuid(n), dueOn,
});
const section = (view, key) => view.brief.sections.find(item => item.key === key);
const build = (items, sources = [mail, deals], sales = false) => morningBrief({ today, sources, items },
  new Map([1, 2, 3].map(n => [uuid(n), { subject: 'Message ' + n }])), project, sales);

test('a brief requires the profile, the host and the exact project address', () => {
  const path = crmPaths.deskQueue(project, 'brief');
  assert.equal(savedWorkspacePath(path), path);
  const location = (profile, installed, extra = '') =>
    placeFromLocation(composeNav(navModules, profile, new Set(installed)), crmPaths.inbox(project), '?queue=brief' + extra);
  for (const profile of [realtyNav, saasNav]) {
    assert.equal(location(profile, ['sales', 'lists']), null);
    assert.deepEqual(location(profile, ['desk-brief']), { area: 'brief', view: 'morning' });
    for (const extra of ['&thread=' + uuid(1), '&queue=brief', '&queue=all']) {
      assert.equal(location(profile, ['desk-brief'], extra), null);
      assert.equal(savedWorkspacePath(path + extra), null);
    }
  }
  assert.equal(location(coreNav, ['desk-brief']), null);
});

test('mail uses the server day, oldest first and undated last, with no guessed links', () => {
  const items = [email(4, null), email(1, today), email(2, '2026-12-19'), email(3, null, 'waiting')];
  const view = build(items);
  assert.equal(view.brief.day, today);
  assert.deepEqual(view.brief.sections.map(s => s.key),
    ['new_leads', 'replies', 'follow_ups_today', 'calls_today', 'held', 'gone_quiet', 'waiting', 'review']);
  assert.deepEqual(section(view, 'replies').items.map(row => row.title), ['Sender 2', 'Sender 1', 'Sender 4']);
  assert.equal(section(view, 'waiting').items[0].title, 'Message 3');
  assert(!JSON.stringify(view.brief).includes('Sender 3'));
  assert.equal(view.links.get(items[1].id), crmPaths.mailThread(project, uuid(1)));
  assert.equal(view.links.get(items[3].id), crmPaths.mailThread(project, uuid(3), 'waiting'));
  assert(!view.links.has(items[0].id));
});

test('matching mail times keep the saved order when obligations sort by due date', () => {
  const same = n => ({ ...email(n, today), contactName: 'Pat' });
  const summary = { subject: '  Appointment request ', latestMessageAt: '2026-12-19T11:25:18.123Z' };
  const summaries = new Map([
    [uuid(3), summary], [uuid(2), { subject: 'Appointment  request', latestMessageAt: '2026-12-19T12:25:18+01:00' }],
    [uuid(1), summary],
  ]);
  const view = morningBrief({ today, sources: [mail], items: [same(1), same(2), email(3, today, 'waiting')] },
    summaries, project, false);
  const replies = section(view, 'replies').items;
  assert.deepEqual(replies.map(row => row.stamp.order), ['2 of 2', '1 of 2']);
  assert.deepEqual(replies.map(row => row.time), [today, today]);
  assert.equal(replies[0].stamp.iso, summary.latestMessageAt);
  assert.equal(replies[1].stamp.iso, '2026-12-19T11:25:18.000Z');
  assert.equal(section(view, 'waiting').items[0].stamp, undefined);
  assert.equal(view.links.get(same(1).id), crmPaths.mailThread(project, uuid(1)));
});

test('untitled waiting rows distinguish saved messages without exposing outgoing sender names', () => {
  const summaries = new Map([
    [uuid(1), { subject: ' ', latestMessageAt: '2026-12-21T10:45:03Z' }],
    [uuid(2), { subject: '', latestMessageAt: '2026-12-21T10:45:04Z' }],
  ]);
  const items = [1, 2, 3].map(n => email(n, null, 'waiting'));
  const view = morningBrief({ today, sources: [mail], items }, summaries, project, false);
  const rows = section(view, 'waiting').items;
  assert.deepEqual(rows.map(row => row.title), ['(no subject)', '(no subject)', 'Subject unavailable']);
  assert.notEqual(rows[0].stamp.label, rows[1].stamp.label);
  assert.equal(rows[0].stamp.order, undefined);
  assert.equal(rows[2].stamp, undefined);
  assert(!view.links.has(items[2].id));
  assert(!JSON.stringify(rows).includes('Sender'));
});

test('partial reads never report a known zero or substitute tasks for mail', () => {
  for (const source of [{ ...mail, truncated: true }, { ...mail, coverage: 'incomplete' }]) {
    const view = build([email(1, today), { ...email(2, null, 'waiting'), sourceId: 'tasks' }], [source]);
    assert.equal(section(view, 'waiting').state, 'unavailable');
    assert.equal(section(view, 'replies').truncated, true);
  }
  assert.equal(section(build([]), 'waiting').items.length, 0);
  const denied = build([email(1, today)], [{ ...mail, coverage: 'unavailable' }]);
  assert(denied.brief.sections.every(s => s.state === 'unavailable'));
  assert.equal(denied.links.size, 0);
});

test('follow-ups require independent access, exclude future dates and never infer held leads', () => {
  const items = [followup(1, today), followup(2, '2026-12-20'), followup(3, '2026-12-22')];
  for (const view of [build(items), build(items, [{ ...deals, coverage: 'unavailable' }], true)]) {
    assert(!JSON.stringify(view.brief).includes('Home'));
    assert.equal(view.links.size, 0);
  }
  const view = build(items, [deals], true);
  assert.equal(section(view, 'held').state, 'unavailable');
  assert.deepEqual(section(view, 'follow_ups_today').items.map(item => item.title), ['Home 1']);
  assert.deepEqual(section(view, 'gone_quiet').items.map(item => item.title), ['Home 2']);
  assert.equal(view.links.get(items[1].id), crmPaths.salesDeal(project, uuid(2)));
  assert(!view.links.has(items[2].id));
});
