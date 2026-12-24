/** "How it works" in Settings: drawn from the configuration, safe against its names. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { schemeChart, schemeLabel } from '../../../../packages/crm-ui/src/v2/scheme-chart.ts';

const words = { sources: 'Lead sources', leads: 'Leads', decide: 'You decide', add: 'Add to CRM', refuse: 'Not a fit or spam', closed: 'Out of the list', itself: 'Without asking' };
const stage = (name, outcome = 'open', archived = false) => ({ name, outcome, archived });

test('the way follows the configuration: open stages in order, final ones apart, archived ones left out', () => {
  const chart = schemeChart({ sources: ['Website'], pipeline: { name: 'Sales', stages: [stage('New'), stage('Old', 'open', true), stage('Offer'), stage('Won', 'won'), stage('Lost', 'lost')] }, words });
  assert.match(chart, /t0\["New"\]\nt1\["Offer"\]\nt0 --> t1\nend/);
  assert.match(chart, /way --> f0\(\["Won"\]\)\nway --> f1\(\["Lost"\]\)/);
  assert.doesNotMatch(chart, /Old/);
  assert.match(chart, /decide -->\|"Add to CRM"\| way/);
});

test('a source that opens deals without a person has its own arrow, and only then', () => {
  const pipeline = { name: 'Sales', stages: [stage('New')] };
  assert.match(schemeChart({ sources: ['Website'], pipeline, words, direct: true }), /lead -->\|"Without asking"\| way/);
  assert.doesNotMatch(schemeChart({ sources: ['Website'], pipeline, words }), /Without asking/);
});

test('without sources or stages it promises nothing that is not there', () => {
  const chart = schemeChart({ sources: [], words });
  assert.doesNotMatch(chart, /subgraph|Add to CRM/);
  assert.match(chart, /closed/);
  assert.match(schemeChart({ sources: Array.from({ length: 9 }, (_, i) => `S${i}`), words }), /and 3 more/);
});

test('a name is text: no syntax, no markup, no second line of Mermaid', () => {
  for (const name of ['a"] --> x["b', 'x\nclick s0 "https://files.example.test"', '<img src=x onerror=alert(1)>', 'end', 'a|b;c', '](javascript:1)', '`x`', '%%{init: {}}%%']) {
    const label = schemeLabel(name).replaceAll('<br/>', ' ');
    assert.doesNotMatch(label, /["`[\](){}<>|;\n]/, name);
    const chart = schemeChart({ sources: [name], words });
    assert.equal(chart.split('\n').length, schemeChart({ sources: ['x'], words }).split('\n').length);
  }
  assert.equal(schemeLabel(''), '\u2026');
  assert.equal(schemeLabel('Vehicle enquiries, before the move'), 'Vehicle enquiries,<br/>before the move');
});
