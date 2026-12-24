import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { todayHostView, todayPerson, unknownTodayCounts, todayLead } from '../../app/_workspace/today-view.ts';

const mail='44444444-4444-4444-8444-444444444444';
const deal='55555555-5555-4555-8555-555555555555';
const contact='33333333-3333-4333-8333-333333333333';
const read=()=>({
  today:'2026-12-10',
  sources:[
    {id:'mail',kinds:['reply'],coverage:'incomplete',truncated:false},
    {id:'deals',kinds:['followup'],coverage:'complete',truncated:false},
    {id:'tasks',kinds:['promised','waiting'],coverage:'unavailable',truncated:false},
  ],
  items:[
    {id:`mail:${mail}`,kind:'reply',sourceId:'mail',contactId:null,contactName:null,dealId:null,dealName:null,dueOn:null,revision:'1'},
    {id:`deals:${deal}`,kind:'followup',sourceId:'deals',contactId:contact,contactName:'Test buyer',dealId:deal,dealName:'Test listing',dueOn:'2026-12-10',revision:'2'},
  ],
});

test('Today uses the Django day, never guesses reply due when no rule is recorded',()=>{
  const x=todayHostView(read(),'realty','today');
  assert.equal(x.all.today,'2026-12-10');
  assert.deepEqual(x.rows.map(r=>r.id),[`deals:${deal}`]);
  assert.deepEqual(x.counts.reply,{state:'at_least',value:1});
  assert.deepEqual(x.counts.today,{state:'at_least',value:1});
  assert.deepEqual(x.counts.promised,{state:'unknown'});
  assert.match(x.notice,/incomplete/);
});

test('profile owns all wording; source facts and unknowns remain identical',()=>{
  const realty=todayHostView(read(),'realty','followup');
  const saas=todayHostView(read(),'saas','followup');
  assert.deepEqual(realty.rows,saas.rows);
  assert.equal(realty.all.sources[1].label,'Opportunities');
  assert.equal(saas.all.sources[1].label,'Deals');
  assert.match(todayLead('realty'),/Realty advisor/);
  assert.match(todayLead('saas'),/Project team/);
});

test('no unread source becomes a known zero on an empty queue',()=>{
  const x=read();x.items=[];
  const queue=todayHostView(x,'saas','today');
  assert.deepEqual(queue.rows,[]);
  assert.deepEqual(queue.counts.today,{state:'unknown'});
  assert.deepEqual(queue.counts.promised,{state:'unknown'});
  assert.ok(queue.notice);
  assert.deepEqual(unknownTodayCounts.waiting,{state:'unknown'});
});

test('a selected person never inherits a permission or an actionable panel from obligations',()=>{
  const queue=todayHostView(read(),'realty','followup').all;
  const person=todayPerson(queue,`deals:${deal}`);
  assert.equal(person.name,'Test buyer');
  assert.equal(person.outreach,'unknown');
  assert.equal(person.followUp,'unknown');
  for(const part of Object.values(person.tabs)) assert.equal(part.state,'unavailable');
  assert.equal(todayPerson(queue,`mail:${mail}`),null);
  assert.equal(todayPerson(queue,'wrong'),null);
});

test('filter selects only named kinds and read-only view makes no clock-based due decisions',()=>{
  for(const k of ['reply','followup','promised','waiting']){
    const q=todayHostView(read(),'saas',k);
    assert.ok(q.rows.every(r=>r.id.startsWith(k==='reply'?'mail:':k==='followup'?'deals:':'none:')));
  }
  assert.throws(()=>todayHostView(read(),'unknown','today'));
  assert.throws(()=>todayHostView(read(),'saas','all'));
  const body=readFileSync(new URL('../../app/_workspace/today.tsx',import.meta.url),'utf8');
  assert.doesNotMatch(body,/Date\.(now|parse)|new Date\(|onCommand=|onReview=/);
  assert.match(body,/crmWorkspaceObligations/);
  assert.match(body,/before\.accessRevision !== after\.accessRevision/);
});

test('route is server-side default-off and denies an unqualified stage admission',()=>{
  const path=new URL('../../app/(private)/desk/[projectId]/today/page.tsx',import.meta.url);
  const code=readFileSync(path,'utf8');
  assert.match(code,/process\.env\.CRM_WEB_TODAY_HOST !== 'enabled'/);
  assert.match(code,/notFound\(\)/);
  assert.doesNotMatch(code,/send|confirm|apply|mutation/i);
});
