import { appendWaveformFrame } from './waveform.js';
export function finiteMedian(values) {
 const a=Array.from(values).filter(Number.isFinite).sort((a,b)=>a-b);if(!a.length)return 0;
 return (a[Math.floor((a.length-1)/2)]+a[Math.floor(a.length/2)])/2;
}
export function suggestDisplayRange(channels,indices,center=true) {
 const peaks=indices.map(i=>{
  const a=Array.from(channels[i]||[]).filter(Number.isFinite).sort((a,b)=>a-b);if(!a.length)return 0;
  const baseline=center?finiteMedian(a):0;
  return Math.max(Math.abs(a[Math.floor((a.length-1)*.02)]-baseline),Math.abs(a[Math.floor((a.length-1)*.98)]-baseline));
 }).filter(v=>v>0).sort((a,b)=>a-b);
 const peak=peaks.length?peaks[Math.floor((peaks.length-1)*.9)]*1.15:50;
 return [25,50,100,200,500,1000,5000,10000,50000,100000,500000,1000000].find(n=>n>=peak)||Math.ceil(peak);
}
export function appendTimedDisplayFrame(buffer,payload) {
 const end=Number(payload.sourceEndSample),count=payload.data?.[0]?.length||0,start=end-count;
 const previous=Number(buffer.endSample);
 if(Number.isFinite(end)&&end>0&&Number.isFinite(previous)&&previous>0){
  if(start<previous||buffer.samplingRate!==Number(payload.samplingRate)){
   buffer.channels=[];buffer.values=[];buffer.totalSamples=0;
  } else if(start>previous){
   const missing=Math.min(buffer.capacity,start-previous);
   for(const row of buffer.channels){
    // NaN is a display gap, never a reconstructed EEG value.
    for(let i=0;i<missing;i++)row.push(NaN);
    if(row.length>buffer.capacity)row.splice(0,row.length-buffer.capacity);
   }
   buffer.totalSamples+=missing;
  }
 }
 appendWaveformFrame(buffer,payload);
 if(end>0)buffer.endSample=end;
}
