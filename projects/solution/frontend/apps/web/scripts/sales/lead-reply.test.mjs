/** A lead's reply links: the wanted channel first, and nothing a form could smuggle into an address. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { factLabel, plainWords, replyLinks, wantedChannel } from '../../app/_workspace/lead-reply.ts';

const lead = (contactChannel = '', contactHandle = '', intakePhone = '') => ({ contactChannel, contactHandle, intakePhone, replySubject: '', replyText: '' });
const links = (...args) => replyLinks(...args).map(link => link.href);
const mail = 'mailto:sample@example.com?subject=Re%3A%20api_access';

test('the wanted channel comes first', () => {
  assert.deepEqual(links(lead(), 'sample@example.com', 'api_access'), [mail]);
  assert.deepEqual(links(lead('telegram', '@sample_name'), 'sample@example.com', 'api_access'), ['https://t.me/sample_name', mail]);
  assert.deepEqual(links(lead('whatsapp', '+49 (151) 000-0000'), 'sample@example.com', 'api_access'), ['https://wa.me/491510000000', 'tel:+491510000000', mail]);
  assert.deepEqual(links(lead('phone', '', '+491510000000'), 'sample@example.com', 'api_access'), ['tel:+491510000000', mail]);
  assert.deepEqual(links(lead('email', '', '+491510000000'), 'sample@example.com', 'api_access'), [mail, 'tel:+491510000000']);
  assert.equal(wantedChannel(lead('telegram', '@sample_name')), 'Telegram · @sample_name');
  assert.equal(wantedChannel(lead()), undefined);
});

test('an unusable address gives no link', () => {
  for (const handle of ['', 'a b', '@x', 'https://evil.example/t.me/name', '../name', 'name?start=1', 'javascript:alert(1)'])
    assert.deepEqual(links(lead('telegram', handle), '', ''), [], handle);
  for (const handle of ['0151 000', 'call me', '+1', '+49151000/../x']) assert.deepEqual(links(lead('whatsapp', handle), '', ''), [], handle);
  for (const email of ['no address', 'a@example.com,d@example.org', 'a@example.com?bcc=x@example.org', 'a%0Ab@example.com', '"a"@example.com']) assert.deepEqual(links(lead(), email, ''), [], email);
});

test('a form word becomes a readable label', () => {
  assert.equal(factLabel('vehicleUrl'), 'Vehicle url');
  assert.deepEqual(['vehicle_enquiry', 'website', 'Contact form', ''].map(plainWords), ['Vehicle enquiry', 'Website', 'Contact form', '']);
});

test('a prepared answer goes along by mail and WhatsApp, and stays out of a link that is too long', () => {
  const links = text => replyLinks({ ...lead('whatsapp', '+15550100'.padEnd(12, '1')), replySubject: 'Price & access', replyText: text }, 'a@example.com', 'x').map(link => link.href);
  assert.deepEqual(links('Hi & hello\nTom'), ['https://wa.me/15550100111?text=Hi%20%26%20hello%0D%0ATom', 'tel:+15550100111', 'mailto:a@example.com?subject=Price%20%26%20access&body=Hi%20%26%20hello%0D%0ATom']);
  assert.deepEqual(links('я'.repeat(2000)), ['https://wa.me/15550100111', 'tel:+15550100111', 'mailto:a@example.com?subject=Price%20%26%20access']);
});
