import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { currentTodayDeal, todayDealCandidate, todayDealHref } from '../../app/_workspace/today-deal.ts';

const project='22222222-2222-4222-8222-222222222222';
const dealId='44444444-4444-4444-8444-444444444444';
const contactId='55555555-5555-4555-8555-555555555555';
const itemId=`deals:${dealId}`;
const valid=()=>({
  today:'2026-12-10',sources:[
    {id:'mail',kinds:['reply'],coverage:'incomplete',truncated:false},
    {id:'deals',kinds:['followup'],coverage:'complete',truncated:false},
    {id:'tasks',kinds:['promised','waiting'],coverage:'unavailable',truncated:false},
  ],items:[
    {id:itemId,kind:'followup',sourceId:'deals',contactId,contactName:'Synthetic buyer',
      dealId,dealName:'Synthetic property',dueOn:'2026-12-10',revision:'7'},
    {id:'mail:33333333-3333-4333-8333-333333333333',kind:'reply',sourceId:'mail',
      contactId,contactName:'Synthetic buyer',dealId:null,dealName:null,dueOn:null,revision:'2'},
  ],
});
const detail=()=>({deal:{id:dealId,name:'Synthetic property',version:7,
  stage:'viewing',budgetBand:'',closeProbability:30,nextFollowUpOn:'2026-12-10'},
  pipeline:'buyers',outcome:'open',nextStep:'Read only',stageEvidence:'',
  participants:[{contactId,name:'Synthetic buyer',role:'client'}],
  closingOn:null,onHoldUntil:null,product:[],area:'',probabilityReason:'',history:[],leadIds:[]});
const clone=x=>structuredClone(x);
const host=readFileSync(new URL('../../app/_workspace/today.tsx',import.meta.url),'utf8');
const page=readFileSync(new URL('../../app/(private)/desk/[projectId]/today/page.tsx',import.meta.url),'utf8');

test('only current selected native deals followup with a linked contact is a candidate',()=>{
  const candidate=todayDealCandidate(valid(),itemId);
  assert.deepEqual(candidate,{obligationId:itemId,dealId,contactId,dueOn:'2026-12-10',revision:'7'});
  assert.equal(todayDealCandidate(valid(),'mail:33333333-3333-4333-8333-333333333333'),null);
  assert.equal(todayDealCandidate(valid(),null),null);
  assert.equal(todayDealCandidate(valid(),'deals:77777777-7777-4777-8777-777777777777'),null);
});

test('missing/unlinked/stale or fraudulent obligations cannot authorize Deal tab',()=>{
  for(const change of [
    x=>x.items[0].dealId=null, x=>x.items[0].contactId=null,
    x=>x.items[0].contactId='wrong', x=>x.items[0].dealId='wrong',
    x=>x.items[0].sourceId='mail', x=>x.items[0].kind='reply',
    x=>x.items[0].id='deals:77777777-7777-4777-8777-777777777777',
    x=>x.items[0].dueOn=null, x=>x.items[0].revision='0',
    x=>x.items[0].revision='7.1', x=>x.items[0].revision='77777777777777777',
  ]){
    const x=valid();change(x);
    assert.equal(todayDealCandidate(x,itemId),null);
  }
});

test('tab requires exact native Deal ID, version/day/open stage AND active client link',()=>{
  const candidate=todayDealCandidate(valid(),itemId);
  assert.equal(currentTodayDeal(candidate,detail()),true);
  for(const change of [
    x=>x.deal.id='77777777-7777-4777-8777-777777777777',
    x=>x.deal.version=8,
    x=>x.deal.nextFollowUpOn='2026-12-11',
    x=>x.deal.nextFollowUpOn=null,
    x=>x.outcome='won',
    x=>x.participants=[],
    x=>x.participants[0].contactId='77777777-7777-4777-8777-777777777777',
    x=>x.participants[0].role='agent',
  ]){
    const x=detail();change(x);assert.equal(currentTodayDeal(candidate,x),false);
  }
});

test('Deal destination is exact same-project, relative, canonical UUID route',()=>{
  assert.equal(todayDealHref(project,dealId),`/desk/${project}/sales/deals/${dealId}`);
  for(const [p,d] of [['../admin',dealId],[project,'../bad'],
    ['AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA',dealId],
    [project,'https://external.example'],[null,dealId], [project,'']]){
    assert.equal(todayDealHref(p,d),null);
  }
});

test('server owns independent Sales flag; Today alone cannot enable a Deal link',()=>{
  assert.match(page,/CRM_WEB_TODAY_HOST !== 'enabled'/);
  assert.match(page,/salesEnabled=\{process\.env\.CRM_WEB_SALES_HOST === 'enabled'\}/);
  assert.match(host,/state\.state === 'ready' && salesEnabled/);
  assert.match(host,/salesEnabled &&/);
  assert.match(host,/SalesDealTab deal=\{currentDeal\.detail\.deal\}/);
  assert.match(host,/todayPerson\(view\.all, selectedId\)/);
  assert.match(host,/deal: \{/);
  assert.doesNotMatch(host,/onStatus=|onConvert=|onMove=|onUndo=|onCommand=|onReview=/);
});

test('current Django Sales+Desk grant is checked before tab and again before navigation',()=>{
  assert.match(host,/guardedSalesRead\(\{ tenantId, projectId, principalId \}, active\.signal/);
  assert.match(host,/crmReviewedSalesDeal\(tenantId, projectId, candidate\.dealId, options\)/);
  assert.match(host,/crmWorkspaceObligations\(tenantId, projectId, options\)/);
  assert.match(host,/candidateNow\.revision !== candidate\.revision/);
  assert.match(host,/currentTodayDeal\(candidateNow, detail\)/);
  assert.match(host,/currentSelection\.current === candidate\.obligationId/);
  assert.match(host,/active\.abort\(\)/);
  assert.match(host,/setCurrentDeal\(null\)/);
  assert.match(host,/setRevision\(value => value \+ 1\)/);
});
