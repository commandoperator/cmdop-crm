/**
 * Sales command review. NOT imported by a Next route.
 * No browser POST/PUT permission, approved digest, session, human confirmation,
 * automatic retry or provider send is granted by a validated command body.
 * Django is authority for JWT, current grants, transactional version conflict,
 * idempotency receipt, final-stage policy and authoritative business mutation.
 */
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const SLUG = /^[a-zA-Z0-9_-]{1,64}$/;
const TEXT_CTRL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const STATUSES = new Set(['new','contacted','qualified','not_now','spam']);
const KINDS=Object.freeze({
  crm_sales_lead_status:{fields:['commandId','expectedVersion','status'], required:['commandId','expectedVersion','status']},
  crm_sales_lead_convert:{fields:['commandId','expectedVersion','contactId','pipeline','evidence','dealName','followUpOn'],
    required:['commandId','expectedVersion','contactId','pipeline','evidence']},
  crm_sales_deal_stage:{fields:['commandId','expectedVersion','stage','evidence','confirmFinal'],
    required:['commandId','expectedVersion','stage','evidence']},
  crm_sales_deal_stage_undo:{fields:['commandId','expectedVersion','evidence','confirmFinal'],
    required:['commandId','expectedVersion','evidence']},
  crm_sales_deal_follow_up:{fields:['commandId','expectedVersion','on'],
    required:['commandId','expectedVersion','on']},
});
const own=(x,k)=>Object.prototype.hasOwnProperty.call(x,k);
const plain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x)&&
  [Object.prototype,null].includes(Object.getPrototypeOf(x));
function day(value){
 if(typeof value!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(value))return false;
 const [year,month,date]=value.split('-').map(Number);
 if(year<1000||year>9999||month<1||month>12||date<1||date>31)return false;
 const dt=new Date(Date.UTC(year,month-1,date));
 return dt.getUTCFullYear()===year&&dt.getUTCMonth()+1===month&&dt.getUTCDate()===date;
}
function evidence(value){
 return typeof value==='string'&&value.trim().length>0&&[...value].length<=10000&&!TEXT_CTRL.test(value);
}

/**
 * Reduce to the exact source-owned serializer shape. A missing optional field
 * stays absent; do not invent server defaults. Returns null for ANY malformed,
 * forbidden or unreviewed command. The server still owns the actual write.
 */
export function projectSalesWriteBody(kind,body){
 const spec=KINDS[kind];
 if(!spec||!plain(body))return null;
 const keys=Object.keys(body);
 if(keys.some(key=>!spec.fields.includes(key))||spec.required.some(key=>!own(body,key)))return null;
 if(typeof body.commandId!=='string'||!UUID.test(body.commandId)||
   !Number.isSafeInteger(body.expectedVersion)||body.expectedVersion<1)return null;
 const result={commandId:body.commandId,expectedVersion:body.expectedVersion};
 if(kind==='crm_sales_lead_status'){
   // `converted` is set only by convert_lead: Django rejects manual status=converted.
   if(!STATUSES.has(body.status))return null;
   return {...result,status:body.status};
 }
 if(kind==='crm_sales_lead_convert'){
   if(typeof body.contactId!=='string'||!UUID.test(body.contactId)||
      typeof body.pipeline!=='string'||!SLUG.test(body.pipeline)||!evidence(body.evidence))return null;
   const out={...result,contactId:body.contactId,pipeline:body.pipeline,evidence:body.evidence};
   if(own(body,'dealName')){
     if(typeof body.dealName!=='string'||[...body.dealName].length>255||TEXT_CTRL.test(body.dealName))return null;
     out.dealName=body.dealName;
   }
   if(own(body,'followUpOn')){
     if(body.followUpOn!==null&&!day(body.followUpOn))return null;
     out.followUpOn=body.followUpOn;
   }
   return out;
 }
 if(kind==='crm_sales_deal_stage'||kind==='crm_sales_deal_stage_undo'){
   if(!evidence(body.evidence))return null;
   if(own(body,'confirmFinal')){
     if(body.confirmFinal!==false)return null;
     // Deliberately deny final-stage confirmation from this source-only slice.
     // A positive `confirmFinal` requires separate human-confirmation/CRM grant
     // and stale-version/replay proof before a route mounts any mutation.
     result.confirmFinal=false;
   }
   result.evidence=body.evidence;
   if(kind==='crm_sales_deal_stage'){
     if(typeof body.stage!=='string'||!SLUG.test(body.stage))return null;
     result.stage=body.stage;
   }
   return result;
 }
 if(kind==='crm_sales_deal_follow_up'){
   if(body.on!==null&&!day(body.on))return null;
   return {...result,on:body.on};
 }
 return null;
}

export const sourceOnlySalesWriteOperations=Object.freeze(Object.keys(KINDS));
