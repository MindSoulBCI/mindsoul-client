import { Blob } from 'node:buffer';
import { describe, it, expect } from 'vitest';
import { inspectModelFile, MODEL_SERVICES, ModelWorkspace } from './model-workspace.js';

function makeFile(parts, name) { const file = new Blob(parts); file.name = name; return file; }

function edf(channels=32, {annotation=false, bdf=false, truncated=false}={}) {
  const ns=channels+(annotation?1:0);const head=256+ns*256;
  const buffer=new Uint8Array(head+ns*4*(bdf?3:2)-(truncated?2:0));buffer.fill(32,0,head);
  const put=(at,len,value)=>buffer.set(new TextEncoder().encode(String(value).padEnd(len,' ')),at);
  put(0,8,'0');if(bdf)buffer[0]=255;
  put(184,8,head);put(236,8,1);put(244,8,1);put(252,4,ns);
  for(let i=0;i<ns;i++){put(256+i*16,16,annotation&&i===ns-1?'EDF Annotations':`CH${i+1}`);put(256+ns*216+i*8,8,4);}
  return makeFile([buffer],bdf?'record.bdf':'record.edf');
}
describe('model file staging without inference',()=>{
  it('inspects all channels and excludes EDF annotation records',async()=>{
    const m=await inspectModelFile(edf(32,{annotation:true}));
    expect(m.channels).toBe(32);expect(m.rate).toBe(4);expect(m.duration).toBe(1);
  });
  it('does not silently clip a 64-channel file into a 32-channel model',async()=>{
    expect((await inspectModelFile(edf(64))).channels).toBe(64);
  });
  it('supports 24-bit BDF metadata',async()=>{expect((await inspectModelFile(edf(32,{bdf:true}))).channels).toBe(32);});
  it('rejects truncated EEG and other file formats',async()=>{
    await expect(inspectModelFile(edf(32,{truncated:true}))).rejects.toThrow('不完整');
    await expect(inspectModelFile(makeFile(['a,b'],'record.csv'))).rejects.toThrow('EDF');
  });
  it('keeps text inference unavailable until its input contract is confirmed',()=>{
    expect(MODEL_SERVICES.text.contractReady).toBe(false);expect(MODEL_SERVICES.text.endpoint).toContain('predict-32ch');
  });
  it('does not restore a removed file when an earlier read completes',async()=>{
    let release;const file=edf();const realSlice=file.slice.bind(file);
    file.slice=(a,b)=>a===0?{arrayBuffer:()=>new Promise(resolve=>{release=()=>realSlice(a,b).arrayBuffer().then(resolve);})}:realSlice(a,b);
    const state={loadVersion:0,$refs:{fileInput:{value:'x'}}};
    const pending=ModelWorkspace.methods.chooseFile.call(state,file);
    ModelWorkspace.methods.clearFile.call(state);await release();await pending;
    expect(state.metadata).toBe(null);expect(state.busy).toBe(false);
  });
});
