/** People and companies come by name: the gateway checks that a page is whole, not the order of its ids. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { directoryPage } from '../../app/apix/crm/_shared/directory-card.mjs';

const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const card = (n, name) => ({ id: id(n), kind: 'contact', name, version: 1, projectVersion: 1 });

test('names decide the order, ids may go up and down', () => {
  const records = [card(9, 'Anna'), card(2, 'Boris'), card(5, 'Zoe')];
  assert.deepEqual(directoryPage({ records, nextCursor: null }, 'contact', id(30))?.records.map(row => row.name), ['Anna', 'Boris', 'Zoe']);
});

test('a page that repeats a record, the one before it, or names another end is no page', () => {
  assert.equal(directoryPage({ records: [card(1, 'Anna'), card(1, 'Anna')], nextCursor: null }, 'contact', null), null);
  assert.equal(directoryPage({ records: [card(1, 'Anna')], nextCursor: null }, 'contact', id(1)), null);
  assert.equal(directoryPage({ records: [card(1, 'Anna')], nextCursor: id(1) }, 'contact', null), null);
  const full = Array.from({ length: 25 }, (_, n) => card(40 - n, `Name ${n}`));
  assert.equal(directoryPage({ records: full, nextCursor: full[24].id }, 'contact', null)?.nextCursor, full[24].id);
  assert.equal(directoryPage({ records: full, nextCursor: full[0].id }, 'contact', null), null);
});
