import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { Board } from '../../app/_lib/api/generated/models/board.zod.ts';
import { DealDetail } from '../../app/_lib/api/generated/models/dealDetail.zod.ts';
import { SalesAccess } from '../../app/_lib/api/generated/models/salesAccess.zod.ts';
import {
  prepareReadOnlyStageReview, selectedStageChoices,
} from '../../app/_workspace/sales-review-preview.ts';
import { createSourceOnlySalesReviewAttempt } from '../../app/_lib/gateway/sales-review-attempt.mjs';

const id = n => '00000000-0000-4000-8000-' + String(n).padStart(12,'0');
const scope={tenantId:id(1),projectId:id(2),principalId:id(3)};
const record={
  id:id(40), name:'Example buyer · plot', stage:'viewing',
  budgetBand:'500k–2M',closeProbability:40,nextFollowUpOn:'2026-12-15',
  version:7,
};
const stages=[
  {key:'new',name:'New',outcome:'open',weight:10,count:0,withBudget:0,deals:[],truncated:false},
  {key:'viewing',name:'Viewing',outcome:'open',weight:45,count:1,withBudget:1,
    deals:[record],truncated:false},
  {key:'offer',name:'Offer',outcome:'open',weight:80,count:0,withBudget:0,deals:[],truncated:false},
  {key:'closed_won',name:'Closed won',outcome:'won',weight:100,count:0,withBudget:0,deals:[],truncated:false},
  {key:'closed_lost',name:'Closed lost',outcome:'lost',weight:0,count:0,withBudget:0,deals:[],truncated:false},
];
const initialBoard=()=>Board.parse({pipeline:'buyers',pipelines:[{key:'buyers',name:'Buyers'}],stages});
const initialDeal=()=>DealDetail.parse({
  deal:record,pipeline:'buyers',outcome:'open',nextStep:'Show the next plot',
  stageEvidence:'Booked synthetic viewing',closingOn:null,onHoldUntil:null,
  product:['Plot'],area:'Example Island',probabilityReason:'Two viewings',
  participants:[],history:[],leadIds:[],
});
const access=()=>SalesAccess.parse({read:true,change:true,final:true,viewerId:'reader-1',tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',accessRevision:'a'.repeat(64)});
const setup=()=>({
  scope:{...scope},isAuthenticated:true,sessionVersion:'current-jwt-session-0004',
  access:access(),deal:initialDeal(),board:initialBoard(),
  to:'offer',evidence:'Client requested offer in synthetic phone call',
});
const clone=x=>structuredClone(x);

test('current generated Deal/Board/Grant compose exact actor/record/revision and a NONFINAL preview; never a command',()=>{
  const input=setup();
  const available=selectedStageChoices(input.deal,input.board);
  assert.ok(available);
  assert.deepEqual(available.current,{key:'viewing',name:'Viewing',outcome:'open'});
  assert.deepEqual(available.available.map(x=>x.key),['new','offer']);
  assert.equal(available.available.some(x=>x.key==='closed_won'),false);
  const prepared=prepareReadOnlyStageReview(input);
  assert.equal(prepared.state,'ready');
  assert.equal(prepared.review.state,'ready');
  assert.equal(prepared.review.access.final,false,'grant does not authorize final UI');
  assert.deepEqual(prepared.selection.stageKeys,{from:'viewing',to:'offer'});
  assert.deepEqual(prepared.selection.stageOutcomes,{from:'open',to:'open'});
  assert.equal(prepared.review.facts.before,'Viewing');
  assert.equal(prepared.review.facts.after,'Offer');
  assert.equal(prepared.review.facts.expectedVersion,7);
  assert.equal(prepared.review.facts.actorId,scope.principalId);
  assert.equal(prepared.review.facts.projectId,scope.projectId);
  assert.equal(prepared.review.facts.recordId,record.id);
  assert.equal(prepared.review.facts.operationId,'crm_sales_deal_stage');
  assert.ok(Object.isFrozen(prepared.selection));
  assert.ok(Object.isFrozen(prepared.selection.scope));
  assert.ok(Object.isFrozen(prepared.review));
  assert.ok(!('body' in prepared),'no command ID or POST body minted by read-only projection');
});

test('first-party Review defaults fail closed when JWT, current actor, project, current grant or stage is missing',()=>{
  const bad=[
    i=>{i.isAuthenticated=false;},
    i=>{i.scope.principalId='non-uuid';},
    i=>{i.scope.projectId='foreign-project';},
    i=>{i.scope.tenantId='foreign-tenant';},
    i=>{i.sessionVersion='';},
    i=>{i.access.read=false;},
    i=>{i.access.change=false;},
    i=>{i.to='';},
    i=>{i.to='viewing';},
    i=>{i.to='not-a-reviewed-stage';},
    i=>{i.to='closed_won';},
    i=>{i.to='closed_lost';},
    i=>{i.evidence='';},
    i=>{i.evidence='Untrusted \u0000 control';},
    i=>{i.deal.outcome='won';},
    i=>{i.board.stages[1].outcome='won';},
    i=>{i.board.stages[2].outcome='won';},
  ];
  for(const edit of bad){
    const x=clone(setup());edit(x);
    const result=prepareReadOnlyStageReview(x);
    assert.notEqual(result.state,'ready',JSON.stringify(x).slice(0,140));
  }
});

test('no guessed pipeline: incomplete/truncated board, duplicate record, wrong name, revision or pipeline refuses',()=>{
  const bad=[
    i=>{i.board.pipeline='sellers';},
    i=>{i.deal.pipeline='sellers';},
    i=>{i.board.stages[1].deals=[];i.board.stages[1].truncated=true;},
    i=>{i.board.stages[1].deals[0].version=8;},
    i=>{i.board.stages[1].deals[0].name='another buyer';},
    i=>{i.board.stages[1].deals[0].stage='contacted';},
    i=>{i.deal.deal.version=8;},
    i=>{i.board.stages[2].deals.push({...record});},
    i=>{i.board.stages.push(clone(i.board.stages[1]));},
    i=>{i.board.stages=[i.board.stages[1]];},
    i=>{i.board.stages[1].key='not_viewing';},
  ];
  for(const edit of bad){
    const x=clone(setup());edit(x);
    assert.notEqual(prepareReadOnlyStageReview(x).state,'ready',JSON.stringify(x).slice(0,180));
  }
});

test('read-only snapshot feeds the independently guarded command fence adapter in a fixture, not an actual browser permission',async()=>{
  const data=prepareReadOnlyStageReview(setup());
  assert.equal(data.state,'ready');
  const selection=data.selection;
  const commandId=id(55);
  const attempt=createSourceOnlySalesReviewAttempt();
  const seen=[];
  let currentVersion=7;
  let currentStage='viewing';
  const deps={
    current:async()=>{seen.push('current');return selection;},
    receipt:async()=>{seen.push('receipt');return {
      viewerId:scope.principalId,tenantId:scope.tenantId,projectId:scope.projectId,
      accessRevision:'a'.repeat(64),
    };},
    sales:async()=>{seen.push('sales');return access();},
    // Normalize the native current DealDetail.deal.stage/outcome read for command fence.
    record:async()=>{seen.push('record');return {
      id:record.id,version:currentVersion,stage:currentStage,outcome:'open',
    };},
    submit:async cmd=>{
      seen.push('submit');currentVersion++;currentStage='offer';
      assert.equal(cmd.operationId,'crm_sales_deal_stage');
      assert.equal(cmd.body.commandId,commandId);
      assert.equal(cmd.body.stage,'offer');
      assert.equal(cmd.body.evidence,setup().evidence);
      return {status:200,body:{
        id:record.id,version:currentVersion,stage:currentStage,outcome:'open',
      }};
    },
  };
  const input={selection,body:{
    commandId,expectedVersion:7,stage:'offer',
    evidence:setup().evidence,confirmFinal:false,
  }};
  assert.deepEqual(await attempt(input,new AbortController().signal,deps),{state:'verified',newVersion:8});
  assert.deepEqual(seen,[
    'current','receipt','sales','record','receipt','sales','current','submit',
    'receipt','sales','record','current',
  ]);
  assert.equal(seen.filter(x=>x==='submit').length,1);
  assert.deepEqual(await attempt(input,new AbortController().signal,deps),{state:'held'});
  // Deliberately injected NO-NETWORK fixture, not a live Django command.
});

test('actual serving Deal page is server-gated, default-off, uses exact GETs and never supplies a write callback',()=>{
  const page=readFileSync(new URL('../../app/(private)/desk/[projectId]/sales/deals/[dealId]/page.tsx',import.meta.url),'utf8');
  const host=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
  const proxy=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  const reads=readFileSync(new URL('../../app/_lib/gateway/browser-reads.ts',import.meta.url),'utf8');
  assert.match(page,/CRM_WEB_STAGE === 'integration'/);
  assert.match(page,/CRM_WEB_SALES_REVIEW_HOST === 'enabled'/);
  assert.match(page,/CRM_WEB_SALES_HOST === 'enabled'/);
  assert.match(host,/useSession\(\)/);
  assert.match(host,/guardedSalesRead\(/);
  for(const source of ['crmReviewedSalesDeal','crmReviewedSalesAccess','crmReviewedSalesBoard'])
    assert.ok(host.includes(source),'only already reviewed GETs may source this review');
  assert.match(host,/const previewAllowed = reviewPreviewEnabled && choices !== null/);
  assert.match(host,/<SalesCommandReview/);
  assert.doesNotMatch(host,/onRequestSubmit\s*=/);
  assert.doesNotMatch(host,/sales-review-attempt|createSourceOnlySalesReviewAttempt|crmSalesDealStage/);
  assert.match(proxy,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  assert.doesNotMatch(reads,/crmSalesDealStage|sales-review-attempt/);
  // The isolated Web test container does not mount the host deployment
  // directory. The persistent Compose negative is checked separately on the build host.
});

test('invalid project, denied native grant and no server flag cannot accidentally enter review mode',()=>{
  const src=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
  assert.match(src,/const previewAllowed = reviewPreviewEnabled && choices !== null/);
  assert.match(src,/state\.grant\?\.read === true && state\.grant\.change === true/);
  assert.match(src,/onMove=\{previewAllowed/);
  assert.match(src,/if \(reviewPreviewEnabled\)/);
  assert.match(src,/new AbortController\(\)/);
  assert.match(src,/active\.signal\.aborted/);
});
