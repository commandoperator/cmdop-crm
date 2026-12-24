import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, existsSync } from 'node:fs';
import { NextRequest } from 'next/server.js';
import { config, proxy } from '../../proxy.ts';
import { salesReadText } from '../../app/_workspace/sales-text.ts';

const project='22222222-2222-4222-8222-222222222222';
const deal='44444444-4444-4444-8444-444444444444';
const origin='http://desk.example.invalid';
const url=part=>`${origin}/desk/${project}/sales/${part}`;
const files={
  leads:'../../app/(private)/desk/[projectId]/sales/leads/page.tsx',
  pipeline:'../../app/(private)/desk/[projectId]/sales/pipeline/page.tsx',
  deal:'../../app/(private)/desk/[projectId]/sales/deals/[dealId]/page.tsx',
};
const content=part=>readFileSync(new URL(files[part],import.meta.url),'utf8');
const pageContent=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
const gateContent=readFileSync(new URL('../../app/_workspace/sales-session.ts',import.meta.url),'utf8');
const coreContent=readFileSync(new URL('../../app/_workspace/sales-read-guard.ts',import.meta.url),'utf8');

function withFlags(t, sales, today) {
  const before={sales:process.env.CRM_WEB_SALES_HOST,today:process.env.CRM_WEB_TODAY_HOST};
  if(sales===undefined)delete process.env.CRM_WEB_SALES_HOST;
  else process.env.CRM_WEB_SALES_HOST=sales;
  if(today===undefined)delete process.env.CRM_WEB_TODAY_HOST;
  else process.env.CRM_WEB_TODAY_HOST=today;
  t.after(()=>{
    for(const [key,value] of Object.entries({CRM_WEB_SALES_HOST:before.sales,CRM_WEB_TODAY_HOST:before.today})){
      if(value===undefined)delete process.env[key];else process.env[key]=value;
    }
  });
}

test('single Next 16 pre-stream proxy only matches Today and Sales routes',()=>{
  assert.deepEqual(config.matcher,['/desk/:projectId/today/:path*','/desk/:projectId/sales/:path*']);
  assert.ok(config.matcher.every(x=>!x.includes('/api/')&&!x.endsWith('/desk/:path*')));
});

test('Leads, Pipeline and Deal have true early HTTP 404 with no stage flag',async t=>{
  withFlags(t,undefined,undefined);
  for(const part of ['leads','pipeline',`deals/${deal}`]){
    const response=proxy(new NextRequest(url(part)));
    assert.equal(response.status,404,part);
    assert.equal(response.headers.get('cache-control'),'private, no-store');
    assert.equal(response.headers.get('set-cookie'),null);
    assert.equal(await response.text(),'Not found.');
  }
});

test('Today enabled cannot turn on Sales; Sales enabled cannot turn on Today',t=>{
  withFlags(t,undefined,'enabled');
  assert.equal(proxy(new NextRequest(url('leads'))).status,404);
  process.env.CRM_WEB_TODAY_HOST=undefined;
  process.env.CRM_WEB_SALES_HOST='enabled';
  assert.equal(proxy(new NextRequest(url('pipeline'))).status,200);
  assert.equal(proxy(new NextRequest(`${origin}/desk/${project}/today`)).status,404);
});

test('Sales requires literal enabled, refuses lookalike flags and never sets a cookie',t=>{
  withFlags(t,undefined,'enabled');
  for(const value of ['false','true','1','ENABLED','enabled ',' enabled','']){
    process.env.CRM_WEB_SALES_HOST=value;
    const result=proxy(new NextRequest(url('leads')));
    assert.equal(result.status,404,value);
    assert.equal(result.headers.get('set-cookie'),null);
  }
  process.env.CRM_WEB_SALES_HOST='enabled';
  const allowed=proxy(new NextRequest(url('deals/'+deal)));
  assert.equal(allowed.status,200);
  assert.equal(allowed.headers.get('x-middleware-next'),'1');
});

test('all three server pages repeat the feature flag and UUID/project checks',()=>{
  for(const [name,path] of Object.entries(files)){
    assert.equal(existsSync(new URL(path,import.meta.url)),true,name);
    const source=content(name);
    assert.match(source,/process\.env\.CRM_WEB_SALES_HOST !== 'enabled'/);
    assert.match(source,/notFound\(\)/);
    assert.match(source,/workspaceId\(/);
  }
  assert.match(content('deal'),/workspaceId\(rawDeal\)/);
});

test('browser state remounts by authenticated actor/session and checks Sales grant around reads',()=>{
  assert.match(pageContent,/isAuthenticated/);
  assert.match(pageContent,/principalId/);
  assert.match(pageContent,/sessionVersion/);
  assert.match(pageContent,/JSON\.stringify\(\[tenantId, projectId, principalId, sessionVersion, page, dealId, reviewPreviewEnabled\]\)/);
  assert.match(coreContent,/await deps\.receipt/);
  assert.match(coreContent,/await deps\.sales/);
  assert.match(coreContent,/before\.accessRevision !== after\.accessRevision/);
  assert.match(coreContent,/afterGrant\.read !== true/);
  assert.match(gateContent,/guardedSalesReadCore/);
  assert.match(pageContent,/guardedSalesRead/);
  assert.match(pageContent,/AbortController/);
  assert.match(pageContent,/window\.addEventListener\('focus'/);
});

test('the page itself writes only a leads mark, its way to a deal and the undo; a deal moves through deal-moves.ts, behind its own switch',()=>{
  const client=readFileSync(new URL('../../app/_lib/gateway/browser-reads.ts',import.meta.url),'utf8');
  // Leads is the V2 LeadsDesk. Add to CRM needs the person's grant and the deployment's switch. The deal page offers only the open stages its
  // preview admits and drops any final move: a final stage is never offered from the Web host.
  assert.match(pageContent,/<LeadsDesk\b/);
  assert.match(pageContent,/moveTargets=\{choices \? choices\.available\.map\(stage => stage\.key\) : undefined\}/);
  assert.match(pageContent,/if \(move\.confirmFinal \|\| !choices!\.available\.some\(stage => stage\.key === move\.stage\)\) return;/);
  assert.match(pageContent,/crmReviewedSalesLeads/);
  assert.match(pageContent,/crmReviewedSalesBoard/);
  assert.match(pageContent,/crmReviewedSalesDeal/);
  // An actor-scoped stage *preview* may now offer onMove, but the Web host
  // must still never import any actual Sales command or expose a submit.
  assert.match(pageContent,/onMove=\{previewAllowed/);
  assert.match(pageContent,/<SalesCommandReview/);
  assert.doesNotMatch(pageContent,/onRequestSubmit\s*=|createSourceOnlySalesReviewAttempt|sales-review-attempt|crmSalesLeadStatus|crmSalesDealStage|crmSalesDealStageUndo|crmSalesDealFollowUp|onStatus=|onUndo=/);
  assert.equal(pageContent.match(/useDealMoves\(\{ enabled: movable,/g).length,2);
  assert.equal(pageContent.match(/moves: movable = false/g).length,2);
  assert.match(pageContent,/onConvert=\{canMark && converts \? /);
  assert.doesNotMatch(client,/export function crmReviewedSales(?:LeadStatus|LeadConvert|DealStage|DealStageUndo|DealFollowUp)/);
  assert.equal(existsSync(new URL('../../app/(private)/desk/[projectId]/sales/convert/page.tsx',import.meta.url)),false);
});

test('Sales timestamps are absolute UTC and never pretend to know a business timezone or due date',()=>{
  assert.equal(salesReadText.day(null),'Not set');
  assert.equal(salesReadText.day('2026-12-10'),'2026-12-10');
  assert.equal(salesReadText.when('2026-12-10T09:15:20Z'),'2026-12-10 09:15 UTC');
  assert.equal(salesReadText.when('not-a-time'),'Time unavailable');
  const source=readFileSync(new URL('../../app/_workspace/sales-text.ts',import.meta.url),'utf8');
  assert.doesNotMatch(source,/Date\.now\(|businessDay|overdue|tomorrow|yesterday/);
});
