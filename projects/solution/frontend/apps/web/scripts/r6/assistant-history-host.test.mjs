import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import test from 'node:test';
import { GET, HEAD, OPTIONS, POST, PUT } from '../../app/api/apix/crm/[...path]/route.ts';

const file = rel => readFileSync(new URL(rel, import.meta.url), 'utf8');
const ui = file('../../app/_workspace/assistant-history.tsx');
const view = file('../../app/_workspace/assistant-history-view.tsx');
const route = file('../../app/api/apix/crm/[...path]/route.ts');
const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const thread = '33333333-3333-4333-8333-333333333333';
const run = '44444444-4444-4444-8444-444444444444';
const root = 'https://crm.example.test/api/apix/crm/tenants/'+tenant+'/projects/'+project+'/assistant/';
const paths = [
  root + 'access/',
  root + 'threads/',
  root + 'threads/'+thread+'/',
  root + 'runs/'+run+'/events/?after=0',
];
const envVars = [
  'CRM_WEB_STAGE', 'CRM_WEB_ASSISTANT_HOST', 'CRM_WEB_ASSISTANT_READS',
  'CRM_WEB_PROFILE', 'CRM_WEB_TENANT_ID', 'CRM_WEB_PUBLIC_ORIGIN',
  'CRM_WEB_PROXY_VISITOR_SECRET',
];
function scoped(t, extra = {}) {
  const old = Object.fromEntries(envVars.map(k => [k, process.env[k]]));
  for (const k of envVars) delete process.env[k];
  Object.assign(process.env, {
    CRM_WEB_PROFILE:'realty',
    CRM_WEB_TENANT_ID:tenant,
    CRM_WEB_PUBLIC_ORIGIN:'https://crm.example.test',
    CRM_WEB_PROXY_VISITOR_SECRET:'synthetic-proxy-signing-secret-current-0123456789',
    ...extra,
  });
  t.after(() => { for (const k of envVars) {
    if (old[k] === undefined) delete process.env[k];
    else process.env[k] = old[k];
  }});
}

test('the only Web Agent history host is source-only, unmounted in current private routes', () => {
  assert.doesNotMatch(route, /assistant-history|SignedInAssistantHistoryCandidate/);
  assert.doesNotMatch(file('../../app/_lib/gateway/browser-reads.ts'),
    /SignedInAssistantHistoryCandidate|assistant-history/);
  const page = new URL('../../app/(private)/desk/[projectId]/assistant/page.tsx', import.meta.url);
  assert.equal(existsSync(page), false);
  assert.doesNotMatch(file('../../proxy.ts'), /assistant-history/);
});

test('read-only host is derived from authenticated current useSession and scope-key remount', () => {
  assert.match(ui, /useSession\(\)/);
  assert.match(ui, /isAuthenticated.*principalId.*sessionVersion/);
  assert.match(ui, /key=\{JSON\.stringify\(\[/);
  assert.match(ui, /tenantId, projectId, principalId, version/);
  assert.match(ui, /<AuthenticatedHistory/);
  assert.match(ui, /latestScope\.current = scope/);
  assert.match(ui, /selectionRequest\.current\?\.abort\(\)/);
  assert.match(ui, /eventRequest\.current\?\.abort\(\)/);
  assert.match(ui, /if \(!isAuthenticated \|\| !principalId \|\| !version\)/);
});

test('all history reads use exact current Django generated URL/Zod, not a direct or generic fetch', () => {
  assert.match(ui, /describeSourceOnlyAssistantRead\(/);
  assert.match(ui, /djangoFetch<unknown>\(descriptor\.path/);
  assert.match(ui, /origin: undefined/);
  assert.match(ui, /crmWorkspaceInboxAccess\(/);
  assert.match(ui, /sourceOnlyAssistantRead\(scope, request, signal, deps\)/);
  assert.match(ui, /\{ operation: 'access' \}/);
  assert.match(ui, /\{ operation: 'threads' \}/);
  assert.match(ui, /\{ operation: 'thread', threadId: id \}/);
  assert.match(ui, /\{ operation: 'events', runId, after \}/);
  assert.doesNotMatch(ui, /\b(?:crmAssistantAsk|crmAssistantStop|crmAssistantDecide)\s*\(|\bfetch\s*\(|\blocalStorage\s*\./);
});

test('history source advertises read-only, never exposes a guessed Send or Stop button', () => {
  assert.match(view, /AI prompts and approvals are not enabled/);
  assert.match(view, /The AI runner is unavailable\. Saved history can still be read/);
  assert.doesNotMatch(view, />Send</);
  assert.doesNotMatch(view, />Approve</);
  assert.doesNotMatch(view, />Allow once</);
  assert.doesNotMatch(view, />Stop</);
  assert.match(view, /view\.selectedState === 'none'/);
  assert.match(view, /view\.selectedState === 'unavailable'/);
  assert.doesNotMatch(view, /@djangocfg\/api|djangoFetch|useSession/);
});

test('all four Assistant GETs remain actual HTTP404 by default without touching Django', async t => {
  scoped(t);
  const fake = t.mock.method(globalThis, 'fetch', async () => Response.json({ use:true }));
  for (const url of paths) {
    const response = await GET(new Request(url, {headers: {
      Authorization:'Bearer synthetic.jwt.signature',
    }}));
    assert.equal(response.status,404,url);
    assert.equal(response.headers.get('cache-control'),'private, no-store');
  }
  for (const method of [HEAD, OPTIONS, POST, PUT]) {
    assert.equal((await method()).status,404);
  }
  assert.equal(fake.mock.callCount(),0);
});

test('partial/foreign/pretend stage flags never admit Assistant reads', async t => {
  scoped(t);
  const fake=t.mock.method(globalThis,'fetch',async()=>Response.json({use:true}));
  for(const env of [
    {CRM_WEB_STAGE:'integration'},
    {CRM_WEB_ASSISTANT_HOST:'enabled'},
    {CRM_WEB_ASSISTANT_READS:'enabled'},
    {CRM_WEB_STAGE:'integration',CRM_WEB_ASSISTANT_HOST:'enabled'},
    {CRM_WEB_STAGE:'integration',CRM_WEB_ASSISTANT_READS:'enabled'},
    {CRM_WEB_ASSISTANT_HOST:'enabled',CRM_WEB_ASSISTANT_READS:'enabled'},
    {CRM_WEB_STAGE:'production',CRM_WEB_ASSISTANT_HOST:'enabled',CRM_WEB_ASSISTANT_READS:'enabled'},
    {CRM_WEB_STAGE:'integration',CRM_WEB_ASSISTANT_HOST:'ENABLED',CRM_WEB_ASSISTANT_READS:'enabled'},
  ]){
    for (const key of ['CRM_WEB_STAGE','CRM_WEB_ASSISTANT_HOST','CRM_WEB_ASSISTANT_READS'])
      delete process.env[key];
    Object.assign(process.env,env);
    for(const url of paths){
      const res=await GET(new Request(url,{headers:{Authorization:'Bearer synthetic.jwt.signature'}}));
      assert.equal(res.status,404,JSON.stringify(env));
    }
  }
  assert.equal(fake.mock.callCount(),0);
});

test('the real shared Next route remains the same reviewed GET and default-off mutation boundary', () => {
  assert.match(route,/createApiProxyRoute/);
  assert.match(route,/CRM_WEB_STAGE === 'integration'/);
  assert.match(route,/CRM_WEB_ASSISTANT_HOST === 'enabled'/);
  assert.match(route,/CRM_WEB_ASSISTANT_READS === 'enabled'/);
  assert.match(route,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  assert.doesNotMatch(route,/crmAssistantAsk|crmAssistantStop|crmAssistantDecide/);
});
