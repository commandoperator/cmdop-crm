import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { QueryClient } from '@tanstack/react-query';
import {
  directoryListKey, readDirectoryListCached, purgeDirectoryScope, purgeDirectoryIdentity, retireContactLists,
} from '../../app/_lib/gateway/directory-query-cache.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const principal='33333333-3333-4333-8333-333333333333';
const scope={tenantId:tenant,projectId:project,principalId:principal,sessionVersion:7};
const client=()=>new QueryClient({defaultOptions:{queries:{retry:false}}});
const page=(name='Mia')=>({records:[{kind:'contact',id:'44444444-4444-4444-8444-444444444444',name}],nextCursor:null});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));

test('canonical scoped key has no bearer/credentials and distinguishes actor, epoch, tenant, project, kind, filter',()=>{
  const a=directoryListKey(scope,'contact','');
  assert.deepEqual(a.slice(0,3),['crm','directory','web']);
  assert.deepEqual(a, directoryListKey({...scope},'contact',''));
  for(const changed of [
    [ {...scope,tenantId:'other-tenant'}, 'contact','' ],
    [ {...scope,projectId:'other-project'}, 'contact','' ],
    [ {...scope,principalId:'other-principal'}, 'contact','' ],
    [ {...scope,sessionVersion:8}, 'contact','' ],
    [ scope, 'company','' ],[ scope,'contact','Ada' ],
  ])assert.notDeepEqual(a,directoryListKey(...changed));
  assert.equal(JSON.stringify(a).includes('Bearer'),false);
  assert.throws(()=>directoryListKey({...scope,sessionVersion:NaN},'contact',''));
  assert.throws(()=>directoryListKey(scope,'unknown',''));
});

test('ordinary first-page Directory GET is reused on warm navigation without a second read',async()=>{
  const q=client();let reads=0;
  const first=await readDirectoryListCached(q,scope,'contact','',async()=>{reads++;return page('Mia');});
  const warm=await readDirectoryListCached(q,{...scope},'contact','',async()=>{reads++;return page('Other');});
  assert.deepEqual(first,page('Mia'));
  assert.deepEqual(warm,first);
  assert.equal(reads,1);
  q.clear();
});

test('a saved sender retires all current contact filters without touching other scopes or companies',async()=>{
  const q=client();
  const elsewhere=[{...scope,projectId:'another-project'},{...scope,tenantId:'another-tenant'},
    {...scope,sessionVersion:8},{...scope,principalId:'another-person'}];
  for(const s of [scope,...elsewhere])for(const search of ['','Taylor']){
    q.setQueryData(directoryListKey(s,'contact',search),page('Before'));
  }
  q.setQueryData(directoryListKey(scope,'company'),{records:[],nextCursor:null});
  retireContactLists(q,scope);
  for(const search of ['','Taylor']){
    assert.equal(q.getQueryState(directoryListKey(scope,'contact',search)),undefined);
    for(const s of elsewhere)assert.deepEqual(q.getQueryData(directoryListKey(s,'contact',search)),page('Before'));
    const fresh=await readDirectoryListCached(q,scope,'contact',search,()=>page('Taylor'));
    assert.deepEqual(fresh,page('Taylor'));
  }
  assert.deepEqual(q.getQueryData(directoryListKey(scope,'company')),{records:[],nextCursor:null});
  q.clear();
});

test('a pre-save contact read cannot replace the post-save page even if the transport ignores cancellation',async()=>{
  const q=client();
  let finish,signal;
  const pending=readDirectoryListCached(q,scope,'contact','Taylor',s=>{
    signal=s;
    return new Promise(resolve=>{finish=resolve;});
  });
  const cancelled=assert.rejects(pending,{name:'Error',message:'CancelledError'});
  retireContactLists(q,scope);
  assert.equal(signal.aborted,true);
  await readDirectoryListCached(q,scope,'contact','Taylor',()=>page('Taylor'));
  finish(page('Before'));
  await cancelled;
  assert.deepEqual(q.getQueryData(directoryListKey(scope,'contact','Taylor')),page('Taylor'));
  q.clear();
});

test('two simultaneous observers share ONE request for an identical canonical key',async()=>{
  const q=client();let reads=0,finish;
  const io=()=>{reads++;return new Promise(resolve=>{finish=resolve;});};
  const a=readDirectoryListCached(q,scope,'contact','',io);
  const b=readDirectoryListCached(q,scope,'contact','',io);
  assert.equal(reads,1);
  finish(page());
  assert.deepEqual(await a, await b);
  assert.equal(reads,1);q.clear();
});

test('manual refresh, measured staleness and filters refetch only their own key',async()=>{
  const q=client();let n=0;
  const io=()=>{n++;return page(String(n));};
  const first=await readDirectoryListCached(q,scope,'contact','',io,{staleTime:25});
  assert.equal(first.records[0].name,'1');
  await readDirectoryListCached(q,scope,'contact','',io,{staleTime:25});
  assert.equal(n,1);
  await sleep(38);
  assert.equal((await readDirectoryListCached(q,scope,'contact','',io,{staleTime:25})).records[0].name,'2');
  await readDirectoryListCached(q,scope,'contact','',io,{refresh:true});
  assert.equal(n,3);
  await readDirectoryListCached(q,scope,'contact','searched',io);
  assert.equal(n,4);q.clear();
});

test('invalid DirectoryPage cannot poison warm cache or persist as successful disclosure',async()=>{
  const q=client();let n=0;
  await assert.rejects(readDirectoryListCached(q,scope,'contact','',()=>{n++;return page('Bad').records; }));
  await assert.rejects(readDirectoryListCached(q,scope,'contact','',()=>{n++;return {records:[{kind:'company'}],nextCursor:null};}));
  assert.equal(n,2);
  assert.equal(q.getQueryData(directoryListKey(scope,'contact','')),undefined);
  q.clear();
});

test('grant revoked for a project removes that scope without deleting another authorized project',async()=>{
  const q=client(),other={...scope,projectId:'other-project'};
  await readDirectoryListCached(q,scope,'contact','',()=>page('Private'));
  await readDirectoryListCached(q,other,'contact','',()=>page('Other'));
  await purgeDirectoryScope(q,scope);
  assert.equal(q.getQueryData(directoryListKey(scope,'contact','')),undefined);
  assert.equal(q.getQueryData(directoryListKey(other,'contact','')).records[0].name,'Other');
  q.clear();
});

test('logout and auth epoch rotation cancel old reads and purge only the old principal/session',async()=>{
  const q=client();let finish;
  const old=readDirectoryListCached(q,scope,'contact','',signal=>new Promise(resolve=>{
    finish=()=>resolve(page('Late old')); // Intentionally ignores AbortSignal.
  }));
  const next={...scope,sessionVersion:8};
  await readDirectoryListCached(q,next,'contact','',()=>page('New'));
  await purgeDirectoryIdentity(q,{principalId:principal,sessionVersion:7});
  finish();
  await old.catch(()=>undefined);
  assert.equal(q.getQueryData(directoryListKey(scope,'contact','')),undefined);
  assert.equal(q.getQueryData(directoryListKey(next,'contact','')).records[0].name,'New');
  q.clear();
});

test('separate application/SSR QueryClients never share data, and no module-singleton exists',async()=>{
  const a=client(),b=client();let n=0;
  const read=()=>{n++;return page(String(n));};
  await readDirectoryListCached(a,scope,'contact','',read);
  await readDirectoryListCached(b,scope,'contact','',read);
  assert.equal(n,2);a.clear();b.clear();
  const source=readFileSync(new URL('../../app/_lib/gateway/directory-query-cache.mjs',import.meta.url),'utf8');
  assert.doesNotMatch(source,/new\s+QueryClient\s*\(/);
});

test('actual signed-in People route calls a fresh Django DirectoryAccess before any cached list',()=>{
  const source=readFileSync(new URL('../../app/_workspace/people.tsx',import.meta.url),'utf8');
  const frame=readFileSync(new URL('../../app/_workspace/frame.tsx',import.meta.url),'utf8');
  assert.match(source,/useQueryClient\(\)/);
  assert.match(source,/crmDirectoryAccess\(/);
  assert.match(source,/readDirectoryListCached\(/);
  assert.ok(source.indexOf('crmDirectoryAccess(') < source.indexOf('readDirectoryListCached('));
  assert.match(source,/purgeDirectoryScope\(/);
  assert.match(source,/sessionVersion/);
  assert.match(frame,/purgeDirectoryIdentity\(/);
  assert.match(frame,/useSession\(\)/);
  assert.doesNotMatch(source,/localStorage|sessionStorage/);
});


test('People and the Desk are reached through the accepted shell with the canonical registry',()=>{
  const people=readFileSync(new URL('../../app/_workspace/people.tsx',import.meta.url),'utf8');
  const shell=readFileSync(new URL('../../app/_workspace/shell.tsx',import.meta.url),'utf8');
  const projects=readFileSync(new URL('../../app/_workspace/projects.tsx',import.meta.url),'utf8');
  assert.match(shell,/<PrivateLayout requireAuth/);
  assert.doesNotMatch(shell,/CrmShell|v2Route/);
  assert.match(shell,/<WorkspaceHostProvider value=\{\{ brand, profile \}\}>\s*<WorkspaceContextProvider enabled=\{projects\}>\s*<WorkspaceNavProvider brand=\{brand\} profile=\{profile\} modules=\{modules\} assistant=\{assistant\}>\s*\{children\}\s*<\/WorkspaceNavProvider>/);
  assert.match(projects,/<ProjectPane /);
  assert.doesNotMatch(people,/Back to inbox/);
  assert.match(projects,/import \{ Button, Link \} from ['"]@djangocfg\/ui-core['"]/);
  assert.match(projects,/<Link prefetch=\{false\} href=\{crmPaths\.people\(projectId\)\}>People<\/Link>/);
});
