import { describe, expect, it, vi } from 'vitest';

import {
  appendWaveformSamples,
  appendWaveformFrame,
  createWaveformBuffer,
  normalizeEegMatrix,
  normalizeEegSamples,
  renderWaveform,
} from './waveform.js';

describe('normalizeEegSamples', () => {
  it('returns empty for legacy samples payloads', () => {
    expect(
      normalizeEegSamples({
        samples: [10, 14, 18],
      }),
    ).toEqual([]);
  });

  it('reads the first channel from matrix eeg payload', () => {
    expect(
      normalizeEegSamples({
        data: [
          [10, 14, 18],
          [1, 2, 3],
        ],
      }),
    ).toEqual([10, 14, 18]);
  });

  it('coerces first-channel values into finite numbers', () => {
    expect(
      normalizeEegSamples({
        data: [
          ['10', 14, '18.5', null],
          [1, 2, 3, 4],
        ],
      }),
    ).toEqual([10, 14, 18.5]);
  });

  it('filters out non-numeric values', () => {
    expect(
      normalizeEegSamples({
        data: [[10, 'x', 18, null]],
      }),
    ).toEqual([10, 18]);
  });
});

describe('multi-channel waveform', () => {
  it('normalizes every valid EEG channel', () => {
    expect(normalizeEegMatrix({ data: [[1, '2'], [3, 4]] })).toEqual([[1, 2], [3, 4]]);
  });

  it('keeps aligned rolling buffers and metadata', () => {
    const buffer = createWaveformBuffer(3);
    appendWaveformFrame(buffer, {
      samplingRate: 200,
      channelLabels: ['F3', 'F4'],
      data: [[1, 2, 3, 4], [5, 6, 7, 8]],
    });
    expect(buffer.channels).toEqual([[2, 3, 4], [6, 7, 8]]);
    expect(buffer.labels).toEqual(['F3', 'F4']);
    expect(buffer.samplingRate).toBe(200);
  });
});

describe('appendWaveformSamples', () => {
  it('keeps a fixed-size rolling buffer', () => {
    const buffer = createWaveformBuffer(5);

    appendWaveformSamples(buffer, [1, 2, 3]);
    appendWaveformSamples(buffer, [4, 5, 6, 7]);

    expect(buffer.values).toEqual([3, 4, 5, 6, 7]);
  });
});


describe('waveform and marker time alignment', () => {
  it('aligns a short newly received buffer with the newest end of the time axis', () => {
    vi.stubGlobal('window', {devicePixelRatio:1});
    let current = [], eeg = [];
    const ctx = new Proxy({
      beginPath(){current=[];}, moveTo(x,y){current.push([x,y]);}, lineTo(x,y){current.push([x,y]);},
      stroke(){if(this.strokeStyle==='#078b78')eeg=current.slice();},
    }, {get:(t,k)=> k in t ? t[k] : ()=>{}});
    const canvas={getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx};
    try {
      renderWaveform(canvas,{channels:[Array.from({length:20},(_,i)=>i)],labels:['C3'],samplingRate:10},{windowSeconds:4});
      expect(eeg[0][0]).toBeGreaterThan(250);
      expect(eeg.at(-1)[0]).toBe(484);
    } finally {vi.unstubAllGlobals();}
  });
});

it('lets large signals cross neighbouring lanes and uses solid thin comparison traces',()=>{
  vi.stubGlobal('window',{devicePixelRatio:2});
  const clips=[],paths=[],dashes=[];let path=[];
  const ctx=new Proxy({beginPath(){path=[];},moveTo(x,y){path.push([x,y]);},lineTo(x,y){path.push([x,y]);},
    rect(...r){clips.push(r);},setLineDash(d){dashes.push(d);},
    stroke(){paths.push({colour:this.strokeStyle,width:this.lineWidth,points:path.slice()});}},
    {get:(t,k)=>k in t?t[k]:()=>{}});
  const canvas={getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx};
  try{
    renderWaveform(canvas,{channels:[[0,300,-300,0],[0,0,0,0]],labels:['C3','C4'],samplingRate:1},
      {sensitivity:100,windowSeconds:4,sweep:{offset:0,cursor:4,previous:[[0,10,-10,0],[0,1,-1,0]]},comparePrevious:true});
    expect(clips.every(r=>r[1]===24 && r[3]===242)).toBe(true);
    const trace=paths.find(p=>p.colour==='#078b78');
    expect(Math.max(...trace.points.map(p=>p[1]))).toBeGreaterThan(145);
    expect(paths.filter(p=>p.colour==='#8195a3').length).toBe(2);
    expect(trace.width).toBeLessThan(1);
    expect(dashes.every(d=>d.length===0)).toBe(true);
    expect(paths.findIndex(p=>p.colour==='#8195a3')).toBeLessThan(paths.findIndex(p=>p.colour==='#078b78'));
  } finally {vi.unstubAllGlobals();}
});

it('shows the previous screen only to the right of the advancing sweep cursor',()=>{
  vi.stubGlobal('window',{devicePixelRatio:1});const clips=[],texts=[];
  const ctx=new Proxy({rect(...r){clips.push(r);},fillText(s){texts.push(s);}}, {get:(t,k)=>k in t?t[k]:()=>{}});
  const canvas={getBoundingClientRect:()=>({width:500,height:300}),getContext:()=>ctx};
  try{
    renderWaveform(canvas,{channels:[[0,500,-500,0]],labels:['C3'],samplingRate:1},
      {windowSeconds:4,sensitivity:25,comparePrevious:true,sweep:{offset:0,cursor:2,previous:[[0,2,-2,0]]}});
    expect(clips[0]).toEqual([271,24,213,242]);
    expect(clips[1]).toEqual([58,24,426,242]);
    expect(texts.some(s=>s.includes('超'))).toBe(false);
  }finally{vi.unstubAllGlobals();}
});
