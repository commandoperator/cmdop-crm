/**
 * Limited Sales Leads list and default Pipeline board reads.
 * No Next route imports this module and no Sales operation is browser-approved.
 * Django remains authority for current JWT, project grants and row identity.
 * The strict framework compiler must separately approve any live query/path.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { LeadPage } from '../api/generated/models/leadPage.zod.ts';
import { Board } from '../api/generated/models/board.zod.ts';
import { boundedJson } from './scoped-json-read.mjs';

const UUID=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const BEARER=/^Bearer [^\s,]+$/i;
const REQUEST=/^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/sales\/(leads|board)\/$/;
const STATUS=new Set(['new','contacted','qualified','not_now','spam','converted']);
const SLUG=/^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;
const FIELD_CONTROL=/[\u0000-\u001f\u007f]/;
const UTF_CONTROL=/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const HEADERS=Object.freeze({'Cache-Control':'private, no-store',Vary:'Authorization, Accept'});
export const SALES_LIST_LIMITS=Object.freeze({ leads:{items:50,bytes:131072}, board:{stages:64,pipelines:24,perStage:25,bytes:262144} });
export const SALES_LIST_TIMEOUT_MS=3000;
const object=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const text=(v,cap,blank=false)=>typeof v==='string'&&[...v].length<=cap&&
  (blank||v.trim().length>0)&&!FIELD_CONTROL.test(v);
const day=x=>{
 if(typeof x!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(x))return false;
 const [y,m,d]=x.split('-').map(Number);
 if(y<1000||y>9999||m<1||m>12||d<1||d>31)return false;
 const dt=new Date(Date.UTC(y,m-1,d));
 return dt.getUTCFullYear()===y&&dt.getUTCMonth()+1===m&&dt.getUTCDate()===d;
};
const optionalDay=x=>x===null||day(x);

/** No URL decoding fallback. Query must match the compiler's canonical form. */
export function parseSalesListQuery(kind,search='') {
 if(!['leads','board'].includes(kind)||typeof search!=='string'||search.length>200)return null;
 // Board: the first configured pipeline, or exactly one `?pipeline=<key>` in the reviewed key shape.
 // Django answers an unknown key with 403 (callers send only keys a board listed); the projection refuses a board
 // for any other pipeline.
 if(kind==='board'){
  if(search==='')return {pipeline:null};
  const match=/^\?pipeline=([^&=]*)$/.exec(search);
  return match&&SLUG.test(match[1])?{pipeline:match[1]}:null;
 }
 if(search==='')return {status:null,limit:50,after:null};
 if(!search.startsWith('?')||search.length===1||/[%+#\\\s\u007f-\uffff]/.test(search))return null;
 const values=new Map();
 for(const pair of search.slice(1).split('&')) {
  const parts=pair.split('=');
  if(parts.length!==2)return null;
  const [name,value]=parts;
  if(!['status','limit','after'].includes(name)||values.has(name)||!value)return null;
  if(name==='status'&&!STATUS.has(value))return null;
  if(name==='after'&&!UUID.test(value))return null;
  if(name==='limit'&&(!/^(?:[1-9]|[1-4][0-9]|50)$/.test(value)))return null;
  values.set(name,value);
 }
 return {status:values.get('status')??null,limit:values.has('limit')?Number(values.get('limit')):50,
   after:values.get('after')??null};
}

function validLeadCard(x) {
 return object(x)&&UUID.test(x.id??'')&&Number.isSafeInteger(x.version)&&x.version>=1&&
  STATUS.has(x.status)&&text(x.name,255,true)&&text(x.source,64,true)&&
  text(x.form,160,true)&&text(x.intakeEmail,254,true)&&
  typeof x.receivedAt==='string'&&!Number.isNaN(Date.parse(x.receivedAt));
}
function validDealCard(x) {
 return object(x)&&UUID.test(x.id??'')&&Number.isSafeInteger(x.version)&&x.version>=1&&
  text(x.name,255)&&SLUG.test(x.stage??'')&&text(x.budgetBand,64,true)&&
  optionalDay(x.nextFollowUpOn);
}

/**
 * Exact schema projection. A malformed page is unavailable; it must not be
 * replaced with empty list or a guessed total (silent undercounting).
 */
export function projectSalesList(kind,raw,query) {
 if(!object(raw)||!object(query))return null;
 if(kind==='leads') {
  const parsed=LeadPage.safeParse(raw);if(!parsed.success)return null;
  const x=parsed.data;
  if(!Number.isSafeInteger(query.limit)||query.limit<1||query.limit>50||
     (query.status!==null&&!STATUS.has(query.status))||
     (query.after!==null&&!UUID.test(query.after??''))||
     x.leads.length>query.limit)return null;
  const seen=new Set();
  let previousTime=Infinity;
  let previousId=null;
  for(const card of x.leads) {
   if(!validLeadCard(card)||seen.has(card.id) ||
      (query.status!==null&&card.status!==query.status))return null;
   seen.add(card.id);
   const time=Date.parse(card.receivedAt);
   if(time>previousTime||(time===previousTime&&previousId!==null&&card.id>=previousId))return null;
   previousTime=time;previousId=card.id;
  }
  // Django sends a cursor only when this page contains exactly limit rows.
  if(x.leads.length<query.limit&&x.nextCursor!==null)return null;
  if(x.leads.length===query.limit&&x.nextCursor!==x.leads.at(-1)?.id)return null;
  return x; // Zod outputs only published fields, nested extra metadata stripped.
 }
 if(kind==='board') {
  const parsed=Board.safeParse(raw);if(!parsed.success)return null;
  const x=parsed.data;
  if(x.pipelines.length>24||x.stages.length>64)return null;
  if(x.pipelines.length===0) return x.pipeline===''&&x.stages.length===0?x:null;
  const pipelines=new Set();
  for(const p of x.pipelines) {
   if(!SLUG.test(p.key)||!text(p.name,120)||pipelines.has(p.key))return null;
   pipelines.add(p.key);
  }
  if(!pipelines.has(x.pipeline))return null;
  // A selected pipeline comes back as itself, never as another one.
  if(query.pipeline!==null&&x.pipeline!==query.pipeline)return null;
  const stages=new Set();
  const deals=new Set();
  for(const stage of x.stages) {
   if(!SLUG.test(stage.key)||!text(stage.name,120)||stages.has(stage.key)||
       !Number.isSafeInteger(stage.count)||!Number.isSafeInteger(stage.withBudget)||
       stage.withBudget>stage.count||stage.deals.length>25)return null;
   stages.add(stage.key);
   if(stage.truncated){
    if(stage.count<=25||stage.deals.length!==25)return null;
   }else if(stage.count!==stage.deals.length)return null;
   for(const card of stage.deals) {
    if(!validDealCard(card)||card.stage!==stage.key||deals.has(card.id))return null;
    deals.add(card.id);
   }
  }
  return x; // Only known pipeline/stage/DealCard fields leave the product host.
 }
 return null;
}

const respond=(value,status,extra={})=>Response.json(value,{status,headers:{...HEADERS,...extra}});
const deny=()=>respond({detail:'Not found.'},404);
const guest=()=>respond({detail:'Authentication required.'},401,{'WWW-Authenticate':'Bearer'});
const unavailable=()=>respond({detail:'Sales service unavailable.'},503);
const discard=body=>{void body?.cancel?.().catch(()=>undefined);};

/** No actual permission until supplied a separately approved strict framework handler. */
export function createSalesListBoundary(strict,options={}) {
 if(typeof strict?.GET!=='function')throw new TypeError('Strict reviewed proxy GET required');
 const {profile,tenantId,responseTimeoutMs=SALES_LIST_TIMEOUT_MS,
   maxLeadBytes=SALES_LIST_LIMITS.leads.bytes,maxBoardBytes=SALES_LIST_LIMITS.board.bytes}=options;
 if(!isDeploymentProfile(profile)||typeof tenantId!=='string'||!UUID.test(tenantId))
  throw new TypeError('Configured canonical tenant and profile required');
 if(!Number.isSafeInteger(responseTimeoutMs)||responseTimeoutMs<1||responseTimeoutMs>5000||
   !Number.isSafeInteger(maxLeadBytes)||maxLeadBytes<256||maxLeadBytes>SALES_LIST_LIMITS.leads.bytes||
   !Number.isSafeInteger(maxBoardBytes)||maxBoardBytes<256||maxBoardBytes>SALES_LIST_LIMITS.board.bytes)
  throw new TypeError('Sales list response caps may not grow');
 return Object.freeze({async GET(request) {
  let target;try{target=new URL(request.url);}catch{return deny();}
  if(request.method!=='GET'||target.hash||target.username||target.password)return deny();
  const match=REQUEST.exec(target.pathname);
  if(!match||!UUID.test(match[1])||match[1]!==tenantId||!UUID.test(match[2]))return deny();
  const kind=match[3];
  const query=parseSalesListQuery(kind,target.search);
  if(!query)return deny();
  const bearer=request.headers.get('Authorization');
  if(!bearer||!BEARER.test(bearer))return guest();
  let response;try{response=await strict.GET(request);}catch{return unavailable();}
  if(response.status!==200)discard(response.body);
  if(response.status===401)return guest();
  if(response.status===403)return respond({detail:'Sales unavailable.'},403);
  if(response.status===406)return respond({detail:'JSON response required.'},406);
  if(response.status!==200)return unavailable();
  const raw=await boundedJson(response,request.signal,kind==='leads'?maxLeadBytes:maxBoardBytes,responseTimeoutMs);
  const output=projectSalesList(kind,raw,query);
  return output?respond(output,200):unavailable();
 }});
}
