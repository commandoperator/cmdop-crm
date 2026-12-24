import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { isCancelledError, onlineManager, QueryClient } from '@tanstack/react-query';
import {
  clearDeniedDeskAccess, DESK_THREAD_STALE_MS, cachedDeskProjectName, clearDeskProjectPages, clearInactiveDeskProject, deskMailSettingsKey, deskMailThreadKey, deskMailThreadsKey, deskProjectsKey, deskThreadStaleTime,
  cancelPausedInboxReads, deskObligationsKey, deskPeopleAccessKey, purgeDeskIdentity, purgeDeskScope,
} from '../../app/_lib/gateway/desk-query-cache.mjs';
import { clearDeniedDirectoryAccess, directoryListKey } from '../../app/_lib/gateway/directory-query-cache.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const principal='33333333-3333-4333-8333-333333333333';
const source='44444444-4444-4444-8444-444444444444';
const scope={tenantId:tenant,projectId:project,principalId:principal,sessionVersion:7};

test('a return cancels paused Inbox reads only for this project and session', async () => {
  const client = new QueryClient();
  const lists = [deskMailThreadsKey(scope), deskObligationsKey(scope), deskPeopleAccessKey(scope)];
  const body = deskMailThreadKey(scope, source);
  const kept = [deskMailSettingsKey(scope), deskProjectsKey(scope), directoryListKey(scope, 'contact'),
    ...[{ projectId: source }, { tenantId: source }, { principalId: source }, { sessionVersion: 9 }]
      .map(change => deskMailThreadsKey({ ...scope, ...change }))];
  onlineManager.setOnline(false);
  try {
    const pause = queryKey => assert.rejects(client.fetchQuery({ queryKey, queryFn: () => assert.fail('offline') }), isCancelledError);
    const pending = [...lists, body].map(pause);
    const untouched = kept.map(pause);
    assert.equal(cancelPausedInboxReads(client, scope), undefined, 'no observer has selected this conversation');
    await Promise.all(pending);
    for (const key of lists) assert.equal(client.getQueryState(key).isInvalidated, true);
    for (const key of kept) assert.equal(client.getQueryState(key).fetchStatus, 'paused');
    client.clear();
    await Promise.all(untouched);
  } finally {
    client.clear();
    onlineManager.setOnline(true);
  }
});

test('membership loss retires lists, names and pending reads for just this project or workspace', async () => {
  const client = new QueryClient();
  const other = { ...scope, projectId: source };
  const keys = current => [deskMailThreadKey(current, source), directoryListKey(current, 'contact', 'a'),
    directoryListKey(current, 'company')];
  const peers = [{ ...scope, principalId: source }, { ...scope, sessionVersion: 8 }].flatMap(keys);
  for (const key of [...keys(scope), ...keys(other), ...peers]) client.setQueryData(key, 'kept');
  for (const [current, cursor] of [[other, ''], [scope, source]]) {
    client.setQueryData(deskProjectsKey(current, cursor), { viewerId: principal, tenantId: tenant,
      projects: [{ projectId: current.projectId, displayName: 'Known' }] });
  }
  assert.equal(cachedDeskProjectName(client, scope, project), 'Known');
  const pending = [deskProjectsKey(scope, project), directoryListKey(scope, 'contact')].map(queryKey =>
    client.fetchQuery({ queryKey, queryFn: () => new Promise(() => {}) }));
  for (const clear of [clearDeniedDeskAccess, clearDeniedDirectoryAccess]) {
    assert.throws(() => clear(client, scope, undefined));
    clear(client, scope, project);
  }
  await Promise.all(pending.map(read => assert.rejects(read, isCancelledError)));
  assert.equal(cachedDeskProjectName(client, scope, project), null);
  assert.equal(cachedDeskProjectName(client, scope, source), 'Known');
  for (const key of keys(scope)) assert.equal(client.getQueryData(key), undefined);
  for (const key of [...keys(other), ...peers]) assert.equal(client.getQueryData(key), 'kept');
  clearDeniedDeskAccess(client, scope, null);
  clearDeniedDirectoryAccess(client, scope, null);
  assert.equal(cachedDeskProjectName(client, scope, source), null);
  for (const key of keys(other)) assert.equal(client.getQueryData(key), undefined);
  for (const key of peers) assert.equal(client.getQueryData(key), 'kept');
  client.clear();
});

test('Settings refusal removes only the selected project and session, including pending mail', async () => {
  const client = new QueryClient();
  const body = current => deskMailThreadKey(current, source);
  const others = [{ ...scope, projectId: 'other' }, { ...scope, sessionVersion: 8 }, { ...scope, principalId: 'other' }];
  const anotherTenant = { ...scope, tenantId: 'other' };
  for (const key of [deskProjectsKey(scope), body(scope), body(anotherTenant), ...others.map(body)]) {
    client.setQueryData(key, 'kept');
  }
  let signal;
  const pending = client.fetchQuery({ queryKey: deskMailThreadsKey(scope), queryFn: context => {
    signal = context.signal;
    return new Promise(() => {});
  } });
  clearInactiveDeskProject(client, scope);
  assert.equal(signal.aborted, true);
  await assert.rejects(pending, isCancelledError);
  assert.equal(client.getQueryData(body(scope)), undefined);
  assert.equal(client.getQueryData(body(anotherTenant)), 'kept');
  client.setQueryData(body(scope), 'reloaded');
  clearInactiveDeskProject(client, { ...scope, tenantId: null });
  assert.equal(client.getQueryData(body(scope)), undefined);
  for (const key of [deskProjectsKey(scope), ...others.map(body)]) assert.equal(client.getQueryData(key), 'kept');
  client.clear();
});

test('Desk keys carry account, session, tenant and project, never a token',()=>{
  const list=deskMailThreadsKey(scope);
  assert.deepEqual(list.slice(0,3),['crm','desk','web']);
  for(const changed of [
    {...scope,tenantId:'other'},{...scope,projectId:'other'},{...scope,principalId:'other'},{...scope,sessionVersion:8},
  ])assert.notDeepEqual(list,deskMailThreadsKey(changed));
  assert.notDeepEqual(deskMailThreadKey(scope,source),deskMailThreadKey(scope,'other'));
  assert.notDeepEqual(deskProjectsKey(scope,''),deskProjectsKey(scope,source));
  assert.equal(JSON.stringify([list,deskProjectsKey(scope)]).includes('Bearer'),false);
  assert.throws(()=>deskMailThreadsKey({...scope,sessionVersion:NaN}));
  assert.throws(()=>deskMailThreadsKey({...scope,projectId:''}));
  assert.throws(()=>deskMailThreadKey(scope,''));
  assert.throws(()=>deskProjectsKey(scope,'x'.repeat(300)));
});

test('project labels use only successful list pages for this session, viewer and tenant', async () => {
  const client = new QueryClient();
  const read = () => cachedDeskProjectName(client, scope, project);
  const page = (displayName, changes) => ({
    viewerId: principal, tenantId: tenant, projects: [{ projectId: project, displayName }], ...changes,
  });
  client.setQueryData(deskProjectsKey({ ...scope, sessionVersion: 6 }), page('Old session'));
  client.setQueryData(deskProjectsKey({ ...scope, principalId: source }), page('Other reader', { viewerId: source }));
  client.setQueryData(deskMailThreadsKey(scope), page('Other operation'));
  client.setQueryData(deskProjectsKey(scope), page('Wrong viewer', { viewerId: source }));
  client.setQueryData(deskProjectsKey(scope, 'b'), page('Wrong tenant', { tenantId: source }));
  assert.equal(read(), null);
  const key = deskProjectsKey(scope, 'c');
  client.setQueryData(key, page('Current project'));
  assert.equal(read(), 'Current project');
  const other = deskProjectsKey({ ...scope, tenantId: source });
  client.setQueryData(other, page('Conflicting organization', { tenantId: source }));
  assert.equal(read(), null);
  client.removeQueries({ queryKey: other });
  assert.equal(read(), 'Current project');
  await client.invalidateQueries({ queryKey: key });
  assert.equal(read(), null);
  client.setQueryData(key, page(null));
  assert.equal(read(), 'Unnamed project');
  await assert.rejects(client.fetchQuery({ queryKey: key, retry: false, queryFn: () => Promise.reject(new Error('Denied')) }));
  assert.equal(read(), null);
  client.clear();
});

test('a workspace recheck drops all cursor pages for this identity without clearing other reads', async () => {
  const client = new QueryClient();
  const other = { ...scope, tenantId: source };
  const keys = [deskProjectsKey(scope), deskProjectsKey(scope, source), deskProjectsKey(other)];
  const outside = [deskMailThreadsKey(scope), deskProjectsKey({ ...scope, principalId: source }),
    deskProjectsKey({ ...scope, sessionVersion: 8 })];
  for (const queryKey of [...keys, ...outside]) client.setQueryData(queryKey, { ok: true });
  let request;
  const pending = client.fetchQuery({
    queryKey: deskProjectsKey(other, project), retry: false, queryFn: ({ signal }) => new Promise((resolve, reject) => {
      request = signal;
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
    }),
  });
  clearDeskProjectPages(client, scope);
  assert.equal(request.aborted, true);
  await assert.rejects(pending);
  for (const queryKey of keys) assert.equal(client.getQueryData(queryKey), undefined);
  for (const queryKey of outside) assert.deepEqual(client.getQueryData(queryKey), { ok: true });
  client.clear();
});

test('only a ready conversation stays fresh; busy and unavailable are read again',()=>{
  assert.equal(deskThreadStaleTime({state:'ready'}),DESK_THREAD_STALE_MS);
  assert.equal(deskThreadStaleTime({state:'busy'}),0);
  assert.equal(deskThreadStaleTime({state:'unavailable'}),0);
  assert.equal(deskThreadStaleTime(undefined),0);
});

test('a refused project drops its mail; sign-out drops only the old identity',async()=>{
  const client=new QueryClient();
  const other={...scope,projectId:'55555555-5555-4555-8555-555555555555'};
  const next={...scope,sessionVersion:8};
  for(const key of [deskMailThreadsKey(scope),deskMailThreadKey(scope,source),deskMailThreadsKey(other),
    deskProjectsKey(scope),deskMailThreadsKey(next)])client.setQueryData(key,{ok:true});
  await purgeDeskScope(client,scope);
  assert.equal(client.getQueryData(deskMailThreadsKey(scope)),undefined);
  assert.equal(client.getQueryData(deskMailThreadKey(scope,source)),undefined);
  assert.deepEqual(client.getQueryData(deskMailThreadsKey(other)),{ok:true});
  assert.deepEqual(client.getQueryData(deskProjectsKey(scope)),{ok:true});
  await purgeDeskIdentity(client,scope);
  assert.equal(client.getQueryData(deskMailThreadsKey(other)),undefined);
  assert.equal(client.getQueryData(deskProjectsKey(scope)),undefined);
  assert.deepEqual(client.getQueryData(deskMailThreadsKey(next)),{ok:true});
});

test('mail settings clear on project refusal and sign-out, including an in-flight refresh', async () => {
  const client = new QueryClient();
  const other = { ...scope, projectId: '55555555-5555-4555-8555-555555555555' };
  const next = { ...scope, sessionVersion: 8 };
  for (const current of [scope, other, next]) client.setQueryData(deskMailSettingsKey(current), { ok: true });
  const queryKey = deskMailSettingsKey(scope);
  let request;
  const refresh = client.fetchQuery({
    queryKey, staleTime: 0, queryFn: ({ signal }) => new Promise((resolve, reject) => {
      request = signal;
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
    }),
  });
  assert.equal(request.aborted, false);
  await purgeDeskScope(client, scope);
  // TanStack may resolve a cancelled refresh to its previous data. It must not repopulate the cache.
  await refresh;
  assert.equal(request.aborted, true);
  assert.equal(client.getQueryData(queryKey), undefined);
  assert.deepEqual(client.getQueryData(deskMailSettingsKey(other)), { ok: true });
  await purgeDeskIdentity(client, scope);
  assert.equal(client.getQueryData(deskMailSettingsKey(other)), undefined);
  assert.deepEqual(client.getQueryData(deskMailSettingsKey(next)), { ok: true });
  client.clear();
});

test('the cache stays in memory and the identity fence purges the Desk namespace',()=>{
  const source=readFileSync(new URL('../../app/_lib/gateway/desk-query-cache.mjs',import.meta.url),'utf8');
  assert.doesNotMatch(source,/window\.|persistQueryClient|createSyncStoragePersister|indexedDB/);
  const frame=readFileSync(new URL('../../app/_workspace/frame.tsx',import.meta.url),'utf8');
  assert.match(frame,/purgeDeskIdentity\(client, old\)/);
  // Production desk on the V2 MailDesk: no markup of its own, no send control.
  const mail=readFileSync(new URL('../../app/_workspace/mail-desk.tsx',import.meta.url),'utf8');
  assert.match(mail,/<MailDeskView/);
  assert.match(mail,/retry: false/);
  assert.doesNotMatch(mail,/dangerouslySetInnerHTML|<img|<iframe|className=/);
  // The live conversation is read only for an opened row of the current queue.
  assert.match(mail,/enabled: sourceId !== null/);
  assert.match(mail,/const item = selectedId \? kinds\.get\(selectedId\) \?\? null : null/);
  assert.doesNotMatch(mail,/\bsend\b[^\n]*onClick|label: 'Send|onReply/i);
  const view=readFileSync(new URL('../../../../packages/crm-ui/src/mail.tsx',import.meta.url),'utf8');
  assert.doesNotMatch(view,/dangerouslySetInnerHTML|<img|<iframe/);
  assert.match(view,/rel="noopener noreferrer nofollow"/);
  assert.match(view,/referrerPolicy="no-referrer"/);
});
