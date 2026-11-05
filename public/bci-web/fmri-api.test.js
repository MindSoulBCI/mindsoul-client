import {it,expect,vi} from 'vitest';
import {Blob} from 'node:buffer';
import {serviceUrl,submitFmri,validateFmriInput,jsonRequest,artifactLinks,artifactBytes} from './fmri-api.js';
import {parseFmriNpy} from './fmri-volume.js';
import {FmriWorkspace} from './fmri-workspace.js';
const base='http://localhost:8003';
function file(name='a.edf'){const f=new Blob(['not-real-eeg']);f.name=name;return f;}
const meta={channels:32,duration:42,rate:200};
it('requires EDF, 32 channels and at least 42 seconds without converting data',()=>{
 expect(()=>validateFmriInput(file(),meta)).not.toThrow();
 for(const [f,m] of [[file('a.bdf'),meta],[file(),{...meta,duration:41.99}],[file(),{...meta,channels:64}],[file(),{...meta,rate:null}]])expect(()=>validateFmriInput(f,m)).toThrow();
});
it('uploads the original file under edf and retains the asynchronous job URL',async()=>{
 const fetchFn=vi.fn(async(url,options)=>{expect(url).toBe(base+'/v1/predictions/edf');expect(options.method).toBe('POST');expect(options.body.get('edf').name).toBe('a.edf');expect(await options.body.get('edf').text()).toBe('not-real-eeg');return new Response(JSON.stringify({job_id:'x',status:'queued',status_url:'/v1/jobs/x'}),{status:202});});
 expect((await submitFmri(base,file(),meta,{fetchFn})).status_url).toBe('/v1/jobs/x');
});
it('rejects cross-origin job/artifact URLs and credential URLs',()=>{
 expect(()=>serviceUrl(base,'http://evil.example/jobs/x')).toThrow();expect(()=>serviceUrl(base,'http://u:p@localhost:8003/jobs/x')).toThrow();
 expect(artifactLinks(base,{artifacts:{volume_npy:'http://evil.example/x',volume_4d_nifti:{url:'/out/x.nii.gz'}}})).toEqual([{key:'volume_4d_nifti',label:'NIfTI',url:base+'/out/x.nii.gz'}]);
});
it('reports server validation errors without treating them as completed',async()=>{
 await expect(jsonRequest(base,'/health',{fetchFn:async()=>new Response(JSON.stringify({detail:'bad EDF'}),{status:422})})).rejects.toThrow('bad EDF');
});
it('caps result downloads before allocating a huge volume',async()=>{
 await expect(artifactBytes(base,'/x',{maxBytes:2,fetchFn:async()=>new Response(new Uint8Array([1,2,3]))})).rejects.toThrow('过大');
});
function npy(){const header="{'descr': '<f4', 'fortran_order': False, 'shape': (1, 30, 64, 64), }\n";const bytes=new Uint8Array(10+header.length+30*64*64*4);bytes.set([147,78,85,77,80,89,1,0]);new DataView(bytes.buffer).setUint16(8,header.length,true);bytes.set(new TextEncoder().encode(header),10);return bytes.buffer;}
it('parses exact NPY dimensions and rejects truncated or reordered volumes',()=>{
 const b=npy();expect(parseFmriNpy(b).shape).toEqual([1,30,64,64]);expect(()=>parseFmriNpy(b.slice(0,-1))).toThrow('不完整');
 const bad=new Uint8Array(npy());const s=new TextDecoder().decode(bad.slice(10,74)).replace('False','True ');bad.set(new TextEncoder().encode(s),10);expect(()=>parseFmriNpy(bad.buffer)).toThrow('C-order');
});
it('polls queued, preprocessing, predicting and completed without re-uploading',async()=>{
 const statuses=['queued','preprocessing','predicting','completed'];const calls=[];globalThis.localStorage={setItem:vi.fn()};
 const original=globalThis.fetch;globalThis.fetch=vi.fn(async url=>{calls.push(url);const status=statuses.shift();return new Response(JSON.stringify({status,artifacts:status==='completed'?{volume_npy:'/out/a.npy'}:undefined}));});
 try{const s={job:{id:'x',base,status_url:'/v1/jobs/x',status:'queued'},requestVersion:0,waitPoll:async()=>{},persist:vi.fn()};await FmriWorkspace.methods.poll.call(s);expect(s.job.status).toBe('completed');expect(s.links[0].key).toBe('volume_npy');expect(calls).toHaveLength(4);expect(calls.every(u=>u===base+'/v1/jobs/x')).toBe(true);}finally{globalThis.fetch=original;}
});
it('keeps an interrupted job available to resume',async()=>{
 const original=globalThis.fetch;globalThis.fetch=vi.fn(async()=>{throw new Error('offline');});
 try{const s={job:{id:'x',base,status_url:'/v1/jobs/x',status:'predicting'},requestVersion:0};await FmriWorkspace.methods.poll.call(s);expect(s.job.id).toBe('x');expect(s.job.status).toBe('predicting');expect(s.polling).toBe(false);expect(s.error).toContain('继续查询');}finally{globalThis.fetch=original;}
});
