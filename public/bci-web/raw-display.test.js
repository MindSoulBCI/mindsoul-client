import {expect,it,vi} from 'vitest';
import {decodeDisplayFrame,extremaPoints} from './raw-display.js';
import {renderWaveform} from './waveform.js';
it('decodes full-rate float64 samples exactly without averaging or clipping',()=>{
  const data=[[16355.7,-119562.44,0,Math.PI],[0.0000001,1e6,-1e6,42]];
  const bytes=new Uint8Array(64),view=new DataView(bytes.buffer);data.flat().forEach((v,i)=>view.setFloat64(i*8,v,true));
  const payload={encoding:'float64-le-base64',channelCount:2,sampleCount:4,samplingRate:2000,dataB64:btoa(String.fromCharCode(...bytes))};
  const frame=decodeDisplayFrame(payload);expect(frame.data).toEqual(data);expect(frame.samplingRate).toBe(2000);
  expect(()=>decodeDisplayFrame({...payload,sampleCount:5})).toThrow('长度');
});
it('retains isolated high and low samples when pixels are fewer than samples',()=>{
  const samples=Array(10000).fill(0);samples[339]=100000;samples[340]=-200000;
  const points=extremaPoints(samples,400);expect(points).toContainEqual({index:339,value:100000});expect(points).toContainEqual({index:340,value:-200000});
  expect(samples[339]).toBe(100000);expect(points.length).toBeLessThan(1700);
});
it('draws out-of-range values at their true coordinates instead of clamping to flat tops',()=>{
  vi.stubGlobal('window',{devicePixelRatio:1});let points=[],saved=[];
  const ctx=new Proxy({beginPath(){points=[];},moveTo(x,y){points.push([x,y]);},lineTo(x,y){points.push([x,y]);},stroke(){if(this.strokeStyle==='#078b78')saved=points.slice();}}, {get:(o,k)=>k in o?o[k]:()=>{}});
  const canvas={getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx};
  renderWaveform(canvas,{channels:[[0,200,400]],labels:['C3'],samplingRate:1},{windowSeconds:3,sensitivity:100});
  expect(saved[1][1]-saved[0][1]).toBeCloseTo(saved[2][1]-saved[1][1]);
  expect(saved[0][1]).toBeCloseTo(145); // zero volts stays at the lane centre: no hidden demeaning
  expect(saved[2][1]).toBeLessThan(saved[1][1]);vi.unstubAllGlobals();
});
