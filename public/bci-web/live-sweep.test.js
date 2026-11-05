import {describe,it,expect,vi} from 'vitest';
import {sweepWindow,snapshotSweep,sweepBounds} from './live-sweep.js';
import {appendWaveformFrame,createWaveformBuffer,renderWaveform} from './waveform.js';
const add=(buffer,from,to,rate=10)=>appendWaveformFrame(buffer,{samplingRate:rate,channelLabels:['C3'],data:[Array.from({length:to-from},(_,i)=>from+i)]});
describe('ten-second sweep',()=>{
 it('fills from zero, wraps at ten seconds and retains acquired comparison samples',()=>{
  const b=createWaveformBuffer(600);add(b,0,25);let f=sweepWindow(b);
  expect([f.page,f.cursor,f.channels[0][0]]).toEqual([0,25,0]);expect(f.previous).toEqual([]);
  add(b,25,100);f=sweepWindow(b);expect([f.page,f.cursor]).toEqual([0,100]);
  add(b,100,123);f=sweepWindow(b);expect([f.page,f.cursor,f.offset]).toEqual([1,23,0]);
  expect(f.channels[0]).toEqual(Array.from({length:23},(_,i)=>i+100));expect(f.previous[0]).toHaveLength(100);
 });
 it('freezes only the view and keeps collecting exact samples in the live buffer',()=>{
  const b=createWaveformBuffer(600);add(b,0,120);const frozen=snapshotSweep(sweepWindow(b));
  add(b,120,250);expect(frozen.channels[0]).toHaveLength(20);expect(b.channels[0]).toHaveLength(250);
  expect(sweepWindow(b,0).channels[0]).toEqual(Array.from({length:100},(_,i)=>i));
  expect(sweepWindow(b).page).toBe(2);
 });
 it('keeps bounded history and respects a discontinuous sample clock without filling gaps',()=>{
  const b=createWaveformBuffer(150);add(b,0,320);expect(sweepBounds(b).start).toBe(170);
  const f=sweepWindow(b,0);expect(f.page).toBe(1);expect(f.offset).toBe(70);expect(f.channels[0][0]).toBe(170);
  const c=createWaveformBuffer(600);add(c,0,10);c.endSample=345;
  const g=sweepWindow(c);expect(g.page).toBe(3);expect(g.offset).toBe(35);expect(g.channels[0]).toHaveLength(10);
 });
 it('draws the fixed 0–10 axis and never joins the two sweep passes',()=>{
  vi.stubGlobal('window',{devicePixelRatio:1});let paths=[],p=[],labels=[];
  const ctx=new Proxy({beginPath(){p=[]},moveTo(x,y){p.push([x,y])},lineTo(x,y){p.push([x,y])},stroke(){if(this.strokeStyle==='#078b78'||this.strokeStyle==='#8195a3')paths.push(p.slice())},fillText(t){labels.push(t)}},{get:(o,k)=>k in o?o[k]:()=>{}});
  const b=createWaveformBuffer(600);add(b,0,125);const f=sweepWindow(b);
  try{renderWaveform({getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx},f,{windowSeconds:10,sweep:f,comparePrevious:true});
   expect(labels).toContain('0 s');expect(labels).toContain('10 s');expect(labels).not.toContain('-10 s');
   expect(paths).toHaveLength(2);expect(paths[1][0][0]).toBe(58);expect(paths[1].at(-1)[0]).toBeLessThan(170);
  }finally{vi.unstubAllGlobals()}
 });
});
