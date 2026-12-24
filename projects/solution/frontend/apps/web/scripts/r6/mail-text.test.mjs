import assert from 'node:assert/strict';
import test from 'node:test';
import { mailParts } from '../../../../packages/crm-ui/src/mail-text.ts';

const text=parts=>parts.map(p=>p.kind==='text'?p.text:`[${p.label}]`).join('');

test('"text (url)" from the server shows the host only and keeps the full address',()=>{
  const href='https://news.example.com/OPEN?id=100=ABCDEFGH&fl=ABCD==';
  const parts=mailParts(`Shop again\n(${href})\n\nWrite a review`);
  assert.equal(text(parts),'Shop again [news.example.com]\n\nWrite a review');
  assert.deepEqual(parts.find(p=>p.kind==='link'),{kind:'link',href,label:'news.example.com'});
});

test('bare addresses, punctuation and www',()=>{
  assert.equal(text(mailParts('See https://www.example.com/a/b. Thanks')),'See [example.com]. Thanks');
  assert.equal(text(mailParts('Paid (see https://pay.example.org/x)')),'Paid (see [pay.example.org])');
  assert.equal(text(mailParts('Two: (https://a.example/1) and http://b.example/2')),'Two: [a.example] and [b.example]');
});

test('nothing but http and https becomes a link; text is never markup',()=>{
  assert.deepEqual(mailParts('javascript:alert(1) mailto:a@example.com ftp://files.example'),
    [{kind:'text',text:'javascript:alert(1) mailto:a@example.com ftp://files.example'}]);
  assert.deepEqual(mailParts('5 ‹ 6 & 7'),[{kind:'text',text:'5 ‹ 6 & 7'}]);
  assert.deepEqual(mailParts(''),[]);
  for(const part of mailParts('a (https://x.example/‹script›) b'))
    if(part.kind==='link')assert.match(part.href,/^https:\/\/x\.example\//);
});
