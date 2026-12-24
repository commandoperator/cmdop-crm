// Which record a question names: the open one, from the address or the chosen lead, and never another project's.
import assert from 'node:assert/strict';
import test from 'node:test';

import { assistantFocus } from '../../app/_lib/assistant-focus.ts';

const project = '22222222-2222-4222-8222-222222222222', other = '33333333-3333-4333-8333-333333333333', id = '77777777-7777-4777-8777-777777777777';
const at = (address, chosen) => { const url = new URL(address, 'https://crm.example'); return assistantFocus(url.pathname, url.searchParams, chosen); };
const lead = { projectId: project, kind: 'lead', id };

test('the open record is named by kind and id', () => {
  assert.deepEqual(at(`/desk/${project}?thread=${id}&queue=waiting`), { kind: 'thread', id });
  assert.deepEqual(at(`/desk/${project}/people?contact=${id}`), { kind: 'contact', id });
  assert.deepEqual(at(`/desk/${project}/sales/deals/${id}/`), { kind: 'deal', id });
  assert.deepEqual(at(`/desk/${project}/sales/leads`, lead), { kind: 'lead', id });
});

test('nothing is named when nothing, two things or another project is open', () => {
  for (const [address, chosen] of [[`/desk/${project}`], [`/desk/${project}?thread=x`], [`/desk/${project}?thread=${id}&thread=${other}`],
    [`/desk/${project}/today?thread=${id}`], [`/desk/${project}/people?company=${id}`], [`/desk/${project}/sales/leads`], [`/desk/${other}/sales/leads`, lead],
    [`/desk/${project}/sales/pipeline`, lead], [`/desk/${project}`, lead], ['/desk', lead], [`/desk/x?thread=${id}`]]) assert.equal(at(address, chosen), null, address);
});
