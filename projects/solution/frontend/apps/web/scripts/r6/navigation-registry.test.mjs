import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import {fileURLToPath} from 'node:url';
import {crmPaths,crmRoutePatterns,isCrmUuid,savedWorkspacePath} from '../../app/_lib/routes.ts';

const project='11111111-1111-4111-8111-111111111111';
const deal='22222222-2222-4222-8222-222222222222';
const source='33333333-3333-4333-8333-333333333333';
const cursor='44444444-4444-4444-8444-444444444444';
const appRoot=fileURLToPath(new URL('../../app/',import.meta.url));
const workspace=path.join(appRoot,'_workspace');
const read=name=>readFileSync(path.join(workspace,name),'utf8');
function listPages(dir,base=''){
  const files=[];
  for(const ent of readdirSync(dir,{withFileTypes:true})){
    if(ent.name.startsWith('_'))continue;
    const rel=base+'/'+ent.name;
    if(ent.isDirectory())files.push(...listPages(path.join(dir,ent.name),rel));
    else if(ent.isFile()&&ent.name==='page.tsx')files.push(rel.replace(/\/page\.tsx$/,'').replace(/\/\(private\)/g,'')||'/');
  }
  return files;
}

test('every current Next page has exactly one canonical route identity, including real paths only',()=>{
  const pages=listPages(appRoot).sort();
  assert.deepEqual([...new Set(Object.values(crmRoutePatterns))].sort(),pages);
  assert.equal(new Set(Object.values(crmRoutePatterns)).size,Object.keys(crmRoutePatterns).length);
  assert.equal(crmPaths.home(),'/');
  assert.equal(crmPaths.auth(),'/auth');
  assert.equal(crmPaths.health(),'/api/health');
  assert.equal(crmPaths.projects(),'/desk');
});

test('all CRM page builders canonicalize UUID segments and one typed paging query',()=>{
  assert.equal(isCrmUuid(project),true);
  assert.equal(crmPaths.inbox(project),`/desk/${project}`);
  assert.equal(crmPaths.people(project),`/desk/${project}/people`);
  assert.equal(crmPaths.today(project),`/desk/${project}/today`);
  assert.equal(crmPaths.salesLeads(project),`/desk/${project}/sales/leads`);
  assert.equal(crmPaths.salesPipeline(project),`/desk/${project}/sales/pipeline`);
  assert.equal(crmPaths.salesDeal(project,deal),`/desk/${project}/sales/deals/${deal}`);
  assert.equal(crmPaths.inquiry(project,source),`/desk/${project}/inquiries/${source}`);
  assert.equal(crmPaths.inbox(project,cursor),`/desk/${project}?after=${cursor}`);
  assert.equal(crmPaths.inquiry(project,source,cursor),`/desk/${project}/inquiries/${source}?after=${cursor}`);
  assert.equal(crmPaths.inbox(project,undefined),crmPaths.inbox(project));
  assert.equal(crmPaths.mailThread(project,source),`/desk/${project}?thread=${source}`);
  for(const queue of ['all','waiting'])
    assert.equal(crmPaths.mailThread(project,source,queue),`/desk/${project}?queue=${queue}&thread=${source}`);
  assert.throws(()=>crmPaths.mailThread(project,source,'waiting&thread=other'),TypeError);
  for(const bad of ['','../x','https://phishing.example','3333333A-3333-4333-8333-333333333333',`${source}&after=1`])
    assert.throws(()=>crmPaths.mailThread(project,bad));
});

test('malformed, traversal, alternate encoding, external origins and unknown segments fail before href construction',()=>{
  const invalid=['','.', '..','../../auth','/desk','//phishing.example',
    'https://phishing.example','A'.repeat(36),'ABCDEFAB-1111-4111-8111-111111111111',
    project+'?after='+cursor,project+'%2fnext',
    '%2e%2e','foo:bar','\\0', '  '+project,project+'/hello'];
  for(const value of invalid){
    assert.equal(isCrmUuid(value),false,JSON.stringify(value));
    for(const op of [()=>crmPaths.inbox(value),()=>crmPaths.inbox(project,value),
      ()=>crmPaths.inquiry(project,value),()=>crmPaths.salesDeal(project,value)]){
      assert.throws(op,TypeError,JSON.stringify(value));
    }
  }
});

test('host navigation targets come only from registry, no raw anchors/hard redirects or dead pages',()=>{
  const files=['projects.tsx','people.tsx','today.tsx','inquiries.tsx','sales.tsx','assistant-history-view.tsx'];
  for(const file of files){
    const s=read(file);
    assert.doesNotMatch(s,/<a\s/,`${file}: raw anchor instead of UI Link`);
    assert.doesNotMatch(s,/window\.location\.(?:assign|replace|href)|location\.href/,`${file}: full reload`);
    assert.doesNotMatch(s,/<button\s/,`${file}: use @djangocfg/ui-core Button`);
    assert.doesNotMatch(s,/<(?:Link|ButtonLink)\b[^>]*href=\{?\s*['"`]\/(?:desk|auth)/,`${file}: route literal rather than registry`);
  }
  for(const f of ['today.tsx','sales.tsx','inquiries.tsx','people.tsx','projects.tsx']){
    assert.match(read(f),/crmPaths/,f);
  }
  const s=read('config.ts');
  assert.doesNotMatch(s,/SIGN_IN_PATH\s*=\s*['"]\/auth/,`Auth root must come from routes`);
  const now=read('today-deal.ts');
  assert.match(now,/crmPaths\.salesDeal/);
  assert.doesNotMatch(now,/`\/desk\//);
});

test('mail settings links select only one supported read-only pane',()=>{
  const root = crmPaths.settings(project);
  for (const pane of ['mailbox', 'team', 'sending', 'scheme', 'stages', 'choices', 'sources', 'changes']) {
    const href = root + '?pane=' + pane;
    assert.equal(crmPaths.settings(project, pane), href);
    assert.equal(savedWorkspacePath(href), href);
  }
  for (const invalid of ['', 'brands', 'Sources', 'Team', 'team&pane=mailbox', 'team#more']) {
    assert.throws(() => crmPaths.settings(project, invalid), TypeError);
    assert.equal(savedWorkspacePath(root + '?pane=' + invalid), null);
  }
  for (const query of ['pane=team&pane=team', 'pane=team&extra=1', 'pane=%74eam', 'pane=team?x']) {
    assert.equal(savedWorkspacePath(root + '?' + query), null);
  }
});

test('saved workspace navigation restores only canonical read-only links',()=>{
  for (const queue of ['reply', 'all', 'waiting']) {
    for (const path of [crmPaths.deskQueue(project, queue), crmPaths.mailThread(project, source, queue)]) {
      assert.equal(savedWorkspacePath(path), path);
    }
  }
  const desk = crmPaths.inbox(project);
  const people = crmPaths.people(project);
  for (const path of [people, crmPaths.peopleKind(project,'company'), crmPaths.person(project,source), crmPaths.company(project,source), crmPaths.settings(project)]) {
    assert.equal(savedWorkspacePath(path), path);
  }
  for (const path of [null, {}, 4, '', crmPaths.projects(), crmPaths.auth(), crmPaths.menu(project),
    crmPaths.salesLeads(project), desk + '/ext/custom', desk + '/settings?other=1',
    people + '/extra', people + '?kind=contact', people + '?kind=company&contact=' + source,
    people + '?contact=' + source + '&contact=' + project, people + '?contact=invalid',
    people + '?company=' + source, people + '?kind=company&company=invalid',
    people + '?kind=company&company=' + source + '&company=' + project,
    people + '?kind=company&company=' + source + '&contact=' + project,
    people + '?kind=company#extra', people + '?kind=company?ignored', people + '?kind=company&extra=1',
    'https://example.invalid' + desk, '/' + desk, desk + '/../other', desk + '#fragment',
    desk + '?thread=bad', desk + '?queue=bad', desk + '?queue=all&queue=all',
    desk + '?queue=all&extra=1', desk + '?queue=waiting?thread=' + source]) {
    assert.equal(savedWorkspacePath(path), null, String(path));
  }
});

test('root authenticated callback follows the registered projects destination',()=>{
  const layout=readFileSync(path.join(appRoot,'layout.tsx'),'utf8');
  assert.match(layout,/import \{ crmPaths \} from ['"]\.\/_lib\/routes['"]/);
  assert.match(layout,/defaultCallback:\s*crmPaths\.projects\(\)/);
  assert.doesNotMatch(layout,/defaultCallback:\s*['"]\/desk/);
});

test('all REAL current App JSX pages use the registered adapter or an intentional JSON diagnostic link',()=>{
  // Check source files recursively; unused synthetic Storybook routes are a
  // different UI and must never receive the Next router.
  const scan=dir=>{
    const result=[];
    for(const ent of readdirSync(dir,{withFileTypes:true})){
      const p=path.join(dir,ent.name);
      if(ent.isDirectory() && !ent.name.startsWith('.') && !ent.name.startsWith('_')) result.push(...scan(p));
      else if(ent.isFile() && ent.name.endsWith('.tsx')) result.push(p);
    }
    return result;
  };
  const files=scan(appRoot);
  assert.ok(files.length>=12,`Unexpectedly narrow page/layout source tree ${files.length}`);
  for(const file of files){
    const content=readFileSync(file,'utf8');
    const relative=path.relative(appRoot,file);
    assert.doesNotMatch(content,/<button\s/,relative+': native action button');
    assert.doesNotMatch(content,/window\.location\.(?:assign|replace|href)|location\.href/,relative+': hard SPA reload');
    if(relative==='page.tsx'){
      // The root is not a page: it sends every visitor to the registered desk route.
      assert.match(content,/redirect\(crmPaths\.projects\(\)\)/);
      assert.doesNotMatch(content,/<a\s/,relative+': raw internal anchor');
    }else{
      assert.doesNotMatch(content,/<a\s/,relative+': raw internal anchor');
      assert.doesNotMatch(content,/\bdefaultCallback:\s*['"]\//,relative+': unregistered sign-in target');
    }
  }
});

test('ui-core links, buttons and router adapter are used; no second router/providing package introduced',()=>{
  const names=['desk.tsx','v2/people.tsx','sales.tsx','assistant.tsx'];
  for(const name of names){
    const source=readFileSync(new URL(`../../../../packages/crm-ui/src/${name}`,import.meta.url),'utf8');
    assert.doesNotMatch(source,/<button\s/,`${name}: use ui-core Button`);
    assert.match(source,/@djangocfg\/ui-core/);
    assert.doesNotMatch(source,/from ['"]next\/(?:link|navigation)['"]/);
  }
  const route=read('sales.tsx');
  // Leads (V2 LeadsDesk) opens a linked deal on its own page through the registered route.
  assert.match(route,/onOpenDeal=\{id => navigate\(crmPaths\.salesDeal\(projectId, id\)\)\}/);
  // The deal page (V2 SalesDesk) goes back to the registered Pipeline route.
  // Back from a deal returns to its pipeline (withPipeline adds `?pipeline=` only when the board lists several).
  assert.match(route,/onBack=\{\(\) => navigate\(withPipeline\(crmPaths\.salesPipeline\(scope\.projectId\), board, board\?\.pipeline\)\)\}/);
  const salesUi=readFileSync(new URL('../../../../packages/crm-ui/src/sales.tsx',import.meta.url),'utf8');
  assert.match(salesUi,/<ButtonLink\b/);
  assert.doesNotMatch(route,/from ['"]next\/navigation['"]/);
  const frame=read('frame.tsx');
  assert.match(frame,/<BaseApp\b/);
});
