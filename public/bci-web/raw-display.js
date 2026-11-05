export function decodeDisplayFrame(payload) {
  if (payload?.encoding !== 'float64-le-base64') throw new Error('显示数据格式不支持');
  const rows=Number(payload.channelCount), cols=Number(payload.sampleCount);
  if (!Number.isInteger(rows)||rows<1||rows>1024||!Number.isInteger(cols)||cols<1||cols>20000||rows*cols>1000000) throw new Error('显示数据尺寸无效');
  const binary=atob(payload.dataB64 || '');
  if(binary.length!==rows*cols*8) throw new Error('显示数据长度不匹配');
  const bytes=Uint8Array.from(binary,c=>c.charCodeAt(0)), view=new DataView(bytes.buffer);
  const data=Array.from({length:rows},(_,r)=>Array.from({length:cols},(_,c)=>view.getFloat64((r*cols+c)*8,true)));
  if (data.some(row=>row.some(v=>!Number.isFinite(v)))) throw new Error('显示数据含无效数值');
  return {...payload,data};
}

export function extremaPoints(samples, maxBuckets) {
  if (samples.length <= maxBuckets*2) return samples.map((value,index)=>({value,index}));
  if(samples.some(v=>!Number.isFinite(v))){
    const result=[];let from=0;
    while(from<samples.length){
      if(!Number.isFinite(samples[from])){result.push({value:NaN,index:from});from++;continue;}
      let to=from+1;while(to<samples.length&&Number.isFinite(samples[to]))to++;
      result.push(...extremaPoints(samples.slice(from,to),Math.max(1,Math.round(maxBuckets*(to-from)/samples.length))).map(p=>({...p,index:p.index+from})));from=to;
    }return result;
  }
  const result=[];
  for(let bucket=0;bucket<maxBuckets;bucket++) {
    const start=Math.floor(bucket*samples.length/maxBuckets),end=Math.floor((bucket+1)*samples.length/maxBuckets);
    let lo=start,hi=start;
    for(let i=start+1;i<end;i++){if(samples[i]<samples[lo])lo=i;if(samples[i]>samples[hi])hi=i;}
    const indices=[start,lo,hi,end-1].sort((a,b)=>a-b);
    for(const i of [...new Set(indices)])result.push({value:samples[i],index:i});
  }
  return result;
}
