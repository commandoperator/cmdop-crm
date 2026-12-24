import assert from 'node:assert/strict';
import test from 'node:test';

import { buildSwitcher, memberProjectsFrom, switchHref } from '../../app/_workspace/workspace-projects.ts';

const id = (n) => `${String(n).repeat(8)}-1111-4111-8111-111111111111`;
const [harbor, cars, lab, a, b] = [1, 2, 3, 7, 8].map(id);
const answer = {
  viewerId: '5', tenantId: null, organizations: [{ tenantId: a, name: 'Harbor' }, { tenantId: b, name: 'Northline' }],
  projects: [
    { projectId: harbor, tenantId: a, name: 'Harbor', mail: true, sales: false },
    { projectId: cars, tenantId: b, name: 'Sales', mail: false, sales: true },
    { projectId: lab, tenantId: b, name: '', mail: false, sales: false },
  ],
  projectsTruncated: false,
};
const found = memberProjectsFrom(answer, '5');

test('an answer for another account, or from a server without the list, gives nothing', () => {
  assert.equal(memberProjectsFrom(answer, '6'), null);
  for (const wrong of [null, 'x', { viewerId: '5' }, { ...answer, projects: {} }]) assert.equal(memberProjectsFrom(wrong, '5'), null);
});

test('only well-formed, distinct projects of a listed organization are kept', () => {
  const rows = [...answer.projects, answer.projects[0], { ...answer.projects[0], projectId: 'x' }, { ...answer.projects[0], projectId: id(4), tenantId: id(9) },
    null, { ...answer.projects[0], projectId: id(5), name: 7 }];
  assert.deepEqual(memberProjectsFrom({ ...answer, projects: rows }, '5'), found);
  const loose = memberProjectsFrom({ ...answer, projects: [{ ...answer.projects[0], mail: 'yes', sales: 1 }] }, '5').projects[0];
  assert.deepEqual([loose.mail, loose.sales], [false, false]);
});

test('the same section opens in the other project, or its first one', () => {
  const [mail, sales, neither] = found.projects;
  const place = (area, view) => ({ area, view });
  assert.equal(switchHref(mail, place('desk', 'waiting'), true), `/desk/${harbor}?queue=waiting`);
  assert.equal(switchHref(mail, place('sales', 'leads'), true), `/desk/${harbor}`);
  assert.equal(switchHref(sales, place('desk', 'all'), true), `/desk/${cars}/sales/leads`);
  assert.equal(switchHref(sales, place('sales', 'pipeline'), true), `/desk/${cars}/sales/pipeline`);
  assert.equal(switchHref(sales, place('sales', 'leads'), false), `/desk/${cars}/people`);
  assert.equal(switchHref(neither, null, true), `/desk/${lab}/people`);
  assert.equal(switchHref(mail, place('people', 'company'), true), `/desk/${harbor}/people?kind=company`);
  assert.equal(switchHref(sales, place('settings', 'settings'), true), `/desk/${cars}/settings`);
});

test('projects are grouped by company, and a company says its name once', () => {
  const model = buildSwitcher(found, cars, null, true);
  assert.deepEqual([model.name, model.company, model.all], ['Sales', 'Northline', '/desk']);
  assert.deepEqual(model.groups.map((g) => [g.title, g.items.map((i) => [i.name, i.current])]),
    [[undefined, [['Harbor', false]]], ['Northline', [['Sales', true], ['Untitled project', false]]]]);
  assert.equal(buildSwitcher(found, harbor, null, true).company, undefined);
  const one = memberProjectsFrom({ ...answer, projects: answer.projects.slice(0, 1) }, '5');
  assert.deepEqual(buildSwitcher(one, harbor, null, true).groups.map((g) => g.title), [undefined]);
});

test('without the open project there is no switcher', () => {
  assert.equal(buildSwitcher(null, harbor, null, true), null);
  assert.equal(buildSwitcher(found, id(6), null, true), null);
  assert.equal(buildSwitcher(found, null, null, true), null);
});
