// One proposal through the closed route: the fields of its kind, nothing else, and only the one that was asked for.
import assert from 'node:assert/strict';
import test from 'node:test';

import { projectAssistantRead } from '../../app/_lib/gateway/assistant-read-projection.mjs';

const id = '33333333-3333-4333-8333-333333333333', other = '44444444-4444-4444-8444-444444444444';
const read = { mixed: true, sources: [{ kind: 'lead', id: other }, { kind: 'obligations', id: null }] };
const made = (kind, own, change = {}) => ({ id, runId: other, kind, title: 'A suggestion', targetKind: 'lead', targetId: other, createdAt: '2026-12-22T10:00:00Z', payload: { ...own, ...read }, ...change });
const kinds = {
  reply_draft: { text: 'Hello,\n\nYes.', do_not_contact: 'unknown' }, note: { text: 'Prefers mornings' },
  follow_up_date: { on: '2026-12-29', version: 2, do_not_follow_up: 'clear' }, stage_move: { stage: 'viewing', evidence: 'Asked for it', version: 1, final: false },
};
const shown = raw => projectAssistantRead('proposal', raw, id);

test('each kind passes with its own fields', () => {
  for (const [kind, own] of Object.entries(kinds)) assert.deepEqual(shown(made(kind, own)), made(kind, own), kind);
});

test('anything else is not shown', () => {
  const draft = made('reply_draft', kinds.reply_draft), payload = change => made('reply_draft', { ...kinds.reply_draft, ...change });
  for (const [label, raw] of Object.entries({
    'another proposal': { ...draft, id: other }, 'extra field in it': payload({ html: '<b>x</b>' }), 'no text': payload({ text: ' ' }), 'too long': payload({ text: 'x'.repeat(5001) }),
    'a strange gate': payload({ do_not_contact: 'set?' }), 'fields of another kind': made('note', kinds.reply_draft), 'a control character': payload({ text: 'a\u0007b' }),
    'a bad day': made('follow_up_date', { ...kinds.follow_up_date, on: 'soon' }), 'no version': made('stage_move', { ...kinds.stage_move, version: 0 }),
    'a strange source': { ...draft, payload: { ...draft.payload, sources: [{ kind: 'mailbox', id: other }] } }, 'a source with a name': { ...draft, payload: { ...draft.payload, sources: [{ kind: 'lead', id: other, name: 'Ann' }] } },
    'no warning flag': { ...draft, payload: { ...kinds.reply_draft, sources: [] } }, 'unknown kind': { ...draft, kind: 'shell' }, nothing: null,
  })) assert.equal(shown(raw), null, label);
});
