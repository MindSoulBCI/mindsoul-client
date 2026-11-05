import {it,expect,vi,beforeAll} from 'vitest';
import {suggestDisplayRange,appendTimedDisplayFrame} from './display-layout.js';
import {createWaveformBuffer,renderWaveform} from './waveform.js';
import {sweepWindow} from './live-sweep.js';
import {biquad} from './eeg-tools.js';
it('scales EEG variation independently of large DC offsets without altering samples',()=>{
 const row=Array.from({length:1000},(_,i)=>20000+20*Math.sin(i/10));const original=[...row];
 const range=suggestDisplayRange([row],[0],true);
 expect(range).toBe(25);expect(suggestDisplayRange([row],[0],false)).toBe(50000);expect(row).toEqual(original);
});
it('keeps ten-second history across an explicit gap instead of clearing it',()=>{
 const b=createWaveformBuffer(600);
 appendTimedDisplayFrame(b,{data:[Array(100).fill(10)],samplingRate:10,sourceEndSample:100,channelLabels:['C3']});
 appendTimedDisplayFrame(b,{data:[Array(20).fill(20)],samplingRate:10,sourceEndSample:125,channelLabels:['C3']});
 expect(b.channels[0]).toHaveLength(125);expect(b.channels[0].slice(100,105).every(Number.isNaN)).toBe(true);
 const f=sweepWindow(b);expect(f.previous[0]).toHaveLength(100);expect(f.channels[0][5]).toBe(20);
});
it('restarts filter state after absent samples instead of poisoning all later display samples',()=>{
 const out=biquad([1,2,NaN,3,4],1000,40,'lowpass');expect(Number.isNaN(out[2])).toBe(true);expect(out.slice(3).every(Number.isFinite)).toBe(true);
});
it('lifts the pen across missing data even when reducing full-rate samples to pixels',()=>{
 vi.stubGlobal('window',{devicePixelRatio:1});let moves=0,recording=false;
 const ctx=new Proxy({beginPath(){},moveTo(){if(this.strokeStyle==='#078b78')moves++},stroke(){}},{get:(o,k)=>k in o?o[k]:()=>{}});
 const row=Array.from({length:10000},(_,i)=>i===5000?NaN:20*Math.sin(i/10));
 renderWaveform({getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx},{channels:[row],labels:['C3'],samplingRate:1000},{windowSeconds:10,sensitivity:100,centerSignal:true});
 expect(moves).toBeGreaterThanOrEqual(2);vi.unstubAllGlobals();
});
