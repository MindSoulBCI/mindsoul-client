// Desktop-side adapter only; the platform task sources and page content remain authoritative.
(() => {
 if(window.__mindsoulUsageInstalled)return;window.__mindsoulUsageInstalled=true;
 const fetchOriginal=window.fetch.bind(window),jobs=new Map();
 const taskFor=path=>/image\/(?:predict|reconstruct)/.test(path)?'EEG_IMAGE':/emotion\/predict/.test(path)?'EMOTION':/(?:text\/predict|model-gateway\/predict)/.test(path)?'EEG_TEXT':/(?:eeg-model\/predict|eeg\/predict)/.test(path)?'SEIZURE':/v1\/predictions\/edf/.test(path)?'EEG_FMRI':/meg-eeg.*(?:infer|translate|demo|export)/.test(path)?'MEG_EEG':null;
 const readUsage=data=>data?.brain_token_usage||data?.usage?.brain_token_usage||data?.translation?.brain_token_usage||(data?.usage?.available!==undefined?data.usage:null);
 async function fileUsage(body){
  if(typeof FormData==='undefined'||!(body instanceof FormData))return null;
  const file=body.get('file')||body.get('edf');if(!file?.slice||!file?.arrayBuffer||file.size<256)return null;
  const head=new Uint8Array(await file.slice(0,256).arrayBuffer()),decode=(b)=>new TextDecoder('latin1').decode(b).trim();
  const field=(at,n)=>decode(head.slice(at,at+n));
  const ns=Number(field(252,4)),headerSize=Number(field(184,8)),duration=Number(field(244,8));let records=Number(field(236,8));
  if(!Number.isInteger(ns)||ns<1||ns>1024||headerSize!==256+ns*256||duration<=0)return null;
  const data=new Uint8Array(await file.slice(256,headerSize).arrayBuffer());
  const labels=Array.from({length:ns},(_,i)=>decode(data.slice(i*16,i*16+16)));
  const counts=labels.map((_,i)=>Number(decode(data.slice(ns*216+i*8,ns*216+i*8+8))));
  if(counts.some(n=>!Number.isInteger(n)||n<=0))return null;
  const indices=labels.map((_,i)=>i).filter(i=>!/annotations/i.test(labels[i]));
  if(!indices.length||!indices.every(i=>counts[i]===counts[indices[0]]))return null;
  const available=Math.floor((file.size-headerSize)/(counts.reduce((a,b)=>a+b,0)*(head[0]===255?3:2)));
  if(records<0)records=available;if(records<1||available<records)return null;
  return {available:true,channel_count:indices.length,sampling_rate_hz:counts[indices[0]]/duration,valid_samples:counts[indices[0]]*records,source_type:'uploaded_eeg'};
 }
 async function policy(task){return await window.__TAURI__.core.invoke('prepare_model_usage',{taskType:task});}
 function noCharge(mode,usage){return {usage_mode:mode,brain_token_usage:usage||{available:false,pending:true,message:'Token 结算中'}};}
 function resultResponse(response,data){const headers=new Headers(response.headers);headers.delete('content-length');headers.delete('content-encoding');return new Response(JSON.stringify(data),{status:response.status,statusText:response.statusText,headers});}
 window.fetch=async(input,init)=>{
  const url=new URL(typeof input==='string'||input instanceof URL?input:input.url,location.href);
  const method=String(init?.method||(input instanceof Request?input.method:'GET')).toUpperCase();
  const job=jobs.get(url.href),task=job?.task||taskFor(url.pathname);
  if(!task||(!job&&method!=='POST')||!window.__TAURI__?.core?.invoke)return fetchOriginal(input,init);
  const selected=job?.usageMode||(await policy(task)).usageMode;

  const inputUsage=selected==='meter'?(job?.inputUsage||await fileUsage(init?.body).catch(()=>null)):null;
  const response=await fetchOriginal(input,init);
  if(!response.ok||!response.headers.get('content-type')?.includes('application/json'))return response;
  const data=await response.clone().json();
  if(data?.status==='failed'||data?.status==='error')return response;
  if(data.usage_record_id){
   const billing=data.brain_token_billing;
   if(billing?.billingEnabled===true&&(billing.applied===true||billing.idempotent===true||billing.mode==='no_billable_usage'))return response;
   throw Error('Token 结算未确认');
  }
  const id=job?.id||'platform-'+crypto.randomUUID();
  if(data.job_id&&data.status!=='completed'){
   const statusUrl=new URL(data.status_url||'/v1/jobs/'+encodeURIComponent(data.job_id),url).href;
   jobs.set(statusUrl,{id,task,inputUsage,usageMode:selected});return resultResponse(response,Object.assign(data,noCharge(selected)));
  }
  if(job&&data.status!=='completed')return response;
  let receipt=noCharge(selected);
  if(selected==='meter'){
   const usage=readUsage(data)||inputUsage;
   const rate=Number(usage?.source_sampling_rate_hz??usage?.sampling_rate_hz),channels=Number(usage?.channel_count);
   const samples=Number(usage?.valid_samples??Math.round(Number(usage?.duration_sec)*rate));
   if(usage&&usage.available!==false&&Number.isFinite(rate)&&Number.isInteger(channels)&&Number.isInteger(samples)&&rate>0&&channels>0&&samples>0){
    try{receipt=await window.__TAURI__.core.invoke('report_model_usage',{usage:{requestId:id,taskType:task,usageMode:selected,channelCount:channels,samplingRateHz:rate,validSamples:samples,sourceType:/\/sample\//.test(url.pathname)||usage.source_type==='official_sample'?'official_sample':'uploaded_eeg'}});}catch(error){throw error;}
   }
  }
  if(receipt.brain_token_billing?.billingEnabled!==true)throw Error('Token 结算未确认');
  Object.assign(data,receipt);if(job)jobs.delete(url.href);
  return resultResponse(response,data);
 };
})();
