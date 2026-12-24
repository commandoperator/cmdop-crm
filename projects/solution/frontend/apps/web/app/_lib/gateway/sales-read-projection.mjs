/**
 * SALES response policy. NOT mounted in a Next route.
 * Three exact read operations: access, individual lead, individual deal.
 * The published strict Django-CFG proxy owns path/method/query compilation;
 * Django is the ONLY real JWT/project/grant/revocation authority. This module
 * cannot grant access and requires a separately approved runtime digest.
 *
 * Lists with free-text query and ALL five versioned Sales commands stay closed.
 * Fail closed on truncation and surprising shape instead of leaking raw JSON.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { SalesAccess } from '../api/generated/models/salesAccess.zod.ts';
import { LeadDetail } from '../api/generated/models/leadDetail.zod.ts';
import { DealDetail } from '../api/generated/models/dealDetail.zod.ts';
import { boundedJson } from './scoped-json-read.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const PATH = /^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/sales\/(access|leads\/([^/]+)|deals\/([^/]+))\/$/;
const BEARER = /^Bearer [^\s,]+$/i;
const FIELD_CONTROLS = /[\u0000-\u001f\u007f]/;
const TEXT_CONTROLS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const OUT = Object.freeze({ 'Cache-Control':'private, no-store', Vary:'Authorization, Accept' });
const LIMITS = Object.freeze({ access:4096, lead:65536, deal:131072 });
export const SALES_READ_LIMITS = LIMITS;
export const SALES_READ_TIMEOUT_MS = 3000;

const object = x => x!==null && typeof x==='object' && !Array.isArray(x);
const boundedString = (x,max,{blank=false,multiline=false}={}) => typeof x==='string' &&
  [...x].length<=max && (blank || x.trim().length>0) &&
  !(multiline?TEXT_CONTROLS:FIELD_CONTROLS).test(x);
const validDay = x => {
  if (typeof x!=='string' || !/^\d{4}-\d{2}-\d{2}$/.test(x)) return false;
  const [y,m,d]=x.split('-').map(Number);
  if(y<1000 || y>9999 || m<1 || m>12 || d<1 || d>31) return false;
  const actual=new Date(Date.UTC(y,m-1,d));
  return actual.getUTCFullYear()===y && actual.getUTCMonth()+1===m && actual.getUTCDate()===d;
};
const validOptionalDay = x => x===null || validDay(x);

export function projectSalesRead(kind,raw,selectedId=null) {
  if (!object(raw) || !['access','lead','deal'].includes(kind)) return null;
  if (kind==='access') {
    const p=SalesAccess.safeParse(raw);
    if(!p.success || p.data.read!==true || (p.data.final && !p.data.change)) return null;
    const { change, final, viewerId, tenantId, projectId, accessRevision }=p.data;
    if(!boundedString(viewerId,64)) return null;
    return { read:true, change, final, viewerId, tenantId, projectId, accessRevision };
  }
  if(typeof selectedId!=='string' || !UUID.test(selectedId)) return null;
  if(kind==='lead') {
    const parsed=LeadDetail.safeParse(raw);
    if(!parsed.success) return null;
    const x=parsed.data;
    if(x.lead.id!==selectedId || !Number.isSafeInteger(x.lead.version) ||
      !boundedString(x.lead.name,255,{blank:true}) ||
      !boundedString(x.lead.source,255,{blank:true}) || !boundedString(x.lead.form,255,{blank:true}) ||
      !boundedString(x.lead.intakeEmail,254,{blank:true}) ||
      !boundedString(x.intakePhone,128,{blank:true}) ||
      !boundedString(x.intakeCompany,255,{blank:true}) ||
      !boundedString(x.message,10000,{blank:true,multiline:true}) ||
      !['','email','phone','telegram','whatsapp'].includes(x.contactChannel) ||
      !boundedString(x.contactHandle,200,{blank:true}) || Object.keys(x.details).length>20 ||
      Object.entries(x.details).some(([k,v])=>!/^[a-z][a-zA-Z0-9]{0,31}$/.test(k)||!boundedString(v,2000,{multiline:true})) ||
      !boundedString(x.replySubject,200,{blank:true}) || !boundedString(x.replyText,8000,{blank:true,multiline:true}) ||
      !boundedString(x.replyAuthor,120,{blank:true}) || (x.replyPreparedAt!==null && !Number.isFinite(Date.parse(x.replyPreparedAt))) ||
      !validOptionalDay(x.nextStepOn) || (x.match!==null && (!boundedString(x.match.name,255) ||
        (x.match.openDeal!==null && (!boundedString(x.match.openDeal.name,255,{blank:true}) || !boundedString(x.match.openDeal.stage,120))))) ||
      x.pipelines.length>24 || new Set(x.pipelines.map(p=>p.key)).size!==x.pipelines.length ||
      x.pipelines.some(p=>!/^[A-Za-z0-9_-]{1,64}$/.test(p.key)||!boundedString(p.name,120)||!boundedString(p.firstStage,120))) return null;
    // The Zod parse strips every unreviewed field, including nested evidence.
    return x;
  }
  const parsed=DealDetail.safeParse(raw);
  if(!parsed.success) return null;
  const x=parsed.data;
  if(x.deal.id!==selectedId || !Number.isSafeInteger(x.deal.version) ||
     !boundedString(x.deal.name,255) || !boundedString(x.deal.stage,64) ||
     !boundedString(x.deal.budgetBand,255,{blank:true}) ||
     !validOptionalDay(x.deal.nextFollowUpOn) ||
     !boundedString(x.pipeline,64) ||
     !boundedString(x.nextStep,10000,{blank:true,multiline:true}) ||
     !boundedString(x.stageEvidence,10000,{blank:true,multiline:true}) ||
     !validOptionalDay(x.closingOn) || !validOptionalDay(x.onHoldUntil) ||
     !boundedString(x.area,255,{blank:true}) ||
     !boundedString(x.probabilityReason,2000,{blank:true,multiline:true}) ||
     x.product.length>32 || x.participants.length>100 || x.history.length>100 ||
     x.leadIds.length>100) return null;
  if (x.product.some(s=>!boundedString(s,255,{blank:true}))) return null;
  const participants=new Set();
  for(const p of x.participants) {
    if(!boundedString(p.name,255) || !boundedString(p.role,64)) return null;
    const id=p.contactId+':'+p.role;
    if(participants.has(id)) return null;
    participants.add(id);
  }
  const events=new Set();
  for(const h of x.history) {
    if(!Number.isSafeInteger(h.id) || h.id<1 || events.has(h.id) ||
       (h.reverses!==null && (!Number.isSafeInteger(h.reverses) || h.reverses<1)) ||
       (h.fromStage!==null && !boundedString(h.fromStage,64)) ||
       !boundedString(h.toStage,64) ||
       !boundedString(h.evidence,10000,{blank:true,multiline:true})) return null;
    events.add(h.id);
  }
  if(new Set(x.leadIds).size!==x.leadIds.length) return null;
  return x;
}

const json=(payload,status,extra={})=>Response.json(payload,{status,headers:{...OUT,...extra}});
const deny=()=>json({detail:'Not found.'},404);
const guest=()=>json({detail:'Authentication required.'},401,{'WWW-Authenticate':'Bearer'});
const unavailable=()=>json({detail:'Sales service unavailable.'},503);
const discard=body=>{void body?.cancel?.().catch(()=>undefined);};

/** Synthetic callback injection; production must pass its ONLY strict, pinned GET. */
export function createSalesReadBoundary(handler, options={}) {
  if(typeof handler?.GET!=='function') throw new TypeError('Strict reviewed GET handler required');
  const { profile, tenantId, responseTimeoutMs=SALES_READ_TIMEOUT_MS,
    limits=LIMITS }=options;
  if(!isDeploymentProfile(profile) || typeof tenantId!=='string' || !UUID.test(tenantId))
    throw new TypeError('Canonical profile and tenant are required');
  if(!Number.isSafeInteger(responseTimeoutMs)||responseTimeoutMs<1||responseTimeoutMs>5000 ||
    !object(limits) || Object.keys(LIMITS).some(k=>!Number.isSafeInteger(limits[k])||
      limits[k]<256||limits[k]>LIMITS[k])) throw new TypeError('Response bounds cannot grow');
  return Object.freeze({async GET(request) {
    let url;
    try{url=new URL(request.url);}catch{return deny();}
    if(request.method!=='GET'||url.search||url.hash||url.username||url.password) return deny();
    const found=PATH.exec(url.pathname);
    if(!found) return deny();
    const [,requestedTenant,projectId,route,leadId,dealId]=found;
    if(!UUID.test(requestedTenant)||requestedTenant!==tenantId||!UUID.test(projectId)) return deny();
    const kind=route==='access'?'access':leadId?'lead':'deal';
    const selectedId=leadId??dealId??null;
    if(kind!=='access' && !UUID.test(selectedId)) return deny();
    const bearer=request.headers.get('Authorization');
    if(!bearer||!BEARER.test(bearer)) return guest();
    let upstream;
    try{upstream=await handler.GET(request);}catch{return unavailable();}
    if(upstream.status!==200) discard(upstream.body);
    if(upstream.status===401) return guest();
    if(upstream.status===403) return json({detail:'Sales unavailable.'},403);
    if(upstream.status===406) return json({detail:'JSON response required.'},406);
    if(upstream.status!==200) return unavailable();
    const raw=await boundedJson(upstream,request.signal,limits[kind],responseTimeoutMs);
    const projected=projectSalesRead(kind,raw,selectedId);
    return projected ? json(projected,200) : unavailable();
  }});
}
