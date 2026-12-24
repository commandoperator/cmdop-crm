import assert from 'node:assert/strict';
import test from 'node:test';
// The conversations package's plain-text rule (what is sent is what the editor shows).
// plain.ts holds only erasable types, so Node strips them and imports it as is.
import { docToPlain } from '../../../../packages/conversations/src/plain.ts';

const p = (...content) => ({ type: 'paragraph', content: content.map((text) => (typeof text === 'string' ? { type: 'text', text } : text)) });
const doc = (...content) => ({ type: 'doc', content });
const item = (...content) => ({ type: 'listItem', content });

test('one line per paragraph; an empty paragraph is an empty line; trailing empties are dropped', () => {
  assert.equal(docToPlain(doc(p('Hi Anna,'), { type: 'paragraph' }, p('See you then.'), { type: 'paragraph' })), 'Hi Anna,\n\nSee you then.');
});

test('marks leave no stars: bold and italic keep only their words', () => {
  const bold = { type: 'text', text: 'Thursday', marks: [{ type: 'bold' }] };
  assert.equal(docToPlain(doc(p('See you ', bold, ' at 3.'))), 'See you Thursday at 3.');
});

test('lists keep a visible marker; ordered lists count from their start; nested items indent', () => {
  const nested = { type: 'bulletList', content: [item(p('a copy'))] };
  assert.equal(
    docToPlain(doc(p('Please bring:'), { type: 'bulletList', content: [item(p('an ID'), nested), item(p('proof of income'))] })),
    'Please bring:\n- an ID\n  - a copy\n- proof of income',
  );
  assert.equal(docToPlain(doc({ type: 'orderedList', attrs: { start: 3 }, content: [item(p('one')), item(p('two'))] })), '3. one\n4. two');
});

test('soft breaks, quotes and rules', () => {
  assert.equal(docToPlain(doc(p('Best,', { type: 'hardBreak' }, 'Mark'))), 'Best,\nMark');
  assert.equal(docToPlain(doc({ type: 'blockquote', content: [p('On Tue you wrote:'), p('Yes.')] })), '> On Tue you wrote:\n> Yes.');
  assert.equal(docToPlain(doc(p('a'), { type: 'horizontalRule' }, p('b'))), 'a\n---\nb');
});
