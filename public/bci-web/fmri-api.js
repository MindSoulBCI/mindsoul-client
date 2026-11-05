export const FMRI_DEFAULT_BASE = 'http://182.150.59.12:8003';
export const FMRI_ARTIFACTS = {volume_4d_nifti:'NIfTI', volume_npy:'NumPy', sample_times:'时间点', edf_features:'EEG 特征', metadata:'元数据'};
export function serviceBase(value) {
  const u=new URL(value);
  if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.search||u.hash)throw new Error('服务地址无效');
  return u.href.replace(/\/$/,'');
}
export function serviceUrl(base,value) {
  const root=serviceBase(base);const u=new URL(value,root+'/');
  if(u.origin!==new URL(root).origin||u.username||u.password||!['http:','https:'].includes(u.protocol))throw new Error('结果地址与模型服务不一致');
  return u.href;
}
export function validateFmriInput(file,metadata) {
  if(!file||!metadata)throw new Error('请选择 EDF 文件');
  if(!/\.edf$/i.test(file.name)||metadata.format==='bdf')throw new Error('fMRI 接口只接受 EDF 文件');
  if(metadata.channels!==32)throw new Error('需要 32 个 EEG 通道');
  if(metadata.duration<42)throw new Error('EEG 时长至少需要 42 秒');
  if(!metadata.rate)throw new Error('请使用统一采样率的 EDF 文件');
}
export async function jsonRequest(base,path,{signal,timeout=15000,fetchFn=fetch,...options}={}) {
  const controller=new AbortController();const cancel=()=>controller.abort();
  if(signal?.aborted)controller.abort();signal?.addEventListener('abort',cancel,{once:true});
  let expired=false;const timer=setTimeout(()=>{expired=true;controller.abort();},timeout);
  try {
    const response=await fetchFn(serviceUrl(base,path),{...options,signal:controller.signal,credentials:'omit',redirect:'error'});
    const data=await response.json().catch(()=>{throw new Error(`服务返回了无效 JSON（HTTP ${response.status}）`);});
    if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:typeof data.error==='string'?data.error:`服务请求失败（HTTP ${response.status}）`);
    return data;
  } catch(e) { if(expired)throw new Error('模型服务请求超时');throw e; }
  finally {clearTimeout(timer);signal?.removeEventListener('abort',cancel);}
}
export async function submitFmri(base,file,metadata,options={}) {
  validateFmriInput(file,metadata);
  const form=new FormData();form.append('edf',file,file.name);
  const result=await jsonRequest(base,'/v1/predictions/edf',{method:'POST',body:form,timeout:120000,...options});
  if(typeof result.job_id!=='string'||!result.job_id)throw new Error('服务未返回任务编号，提交状态待确认');
  const path=result.status_url||`/v1/jobs/${encodeURIComponent(result.job_id)}`;
  serviceUrl(base,path);
  return {...result,status_url:path};
}
export function artifactLinks(base,payload) {
  const results=[];
  for(const [key,label] of Object.entries(FMRI_ARTIFACTS)) {
    for(const source of [payload.artifacts,payload.outputs,payload.result?.artifacts,payload.result,payload]) {
      const item=source?.[key];const value=typeof item==='string'?item:item?.url||item?.download_url||item?.href;
      if(!value)continue;
      try {results.push({key,label,url:serviceUrl(base,value)});}catch{}
      break;
    }
  }
  return results;
}
export async function artifactBytes(base,url,{signal,maxBytes=128*1024*1024,fetchFn=fetch}={}) {
  const r=await fetchFn(serviceUrl(base,url),{signal,credentials:'omit',redirect:'error'});
  if(!r.ok)throw new Error(`结果下载失败（HTTP ${r.status}）`);
  if(Number(r.headers.get('content-length'))>maxBytes){await r.body?.cancel();throw new Error('结果文件过大');}
  if(!r.body?.getReader){const b=await r.arrayBuffer();if(b.byteLength>maxBytes)throw new Error('结果文件过大');return b;}
  const reader=r.body.getReader();let size=0;const chunks=[];
  try {while(true){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;if(size>maxBytes)throw new Error('结果文件过大');chunks.push(value);}}
  catch(e){await reader.cancel().catch(()=>{});throw e;}
  const data=new Uint8Array(size);let at=0;for(const chunk of chunks){data.set(chunk,at);at+=chunk.byteLength;}return data.buffer;
}
