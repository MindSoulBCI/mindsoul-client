// Focus-feedback signal processing (research/experimental; no pretrained classifier weights).
// PSD by Goertzel on a 4-second, Hanning-windowed segment, evaluated at ~1 Hz resolution.
const TARGETS = ['F3','F4','FZ','FC3','FC4','FCZ','C3','C4','CZ','P3','P4','PZ'];
export function focusFeatures(buffer) {
  const rate = Number(buffer?.samplingRate);
  if (!(rate >= 64 && rate <= 4096) || !Array.isArray(buffer?.channels)) return {ok:false,reason:'等待有效采样率与脑电信号'};
  const labels=(buffer.labels||[]).map(x=>String(x).trim().toUpperCase().replace(/[^A-Z0-9]/g,''));
  const indices=labels.map((label,i)=>TARGETS.includes(label)?i:-1).filter(i=>i>=0);
  if (indices.length<2) return {ok:false,reason:'至少需要 2 个有效额-中央-顶区电极映射（F3/F4/Fz/FC/C/P 区）'};
  const length=Math.ceil(rate*4), bins={theta:[],alpha:[],beta:[]}, ratios=[];
  for (const i of indices) {
    const input=buffer.channels[i]; if (!input || input.length<length) continue;
    const s=input.slice(-length);
    if (s.some(v=>!Number.isFinite(v)))continue;
    const min=Math.min(...s), max=Math.max(...s);
    const span=max-min;
    if (!Number.isFinite(span)||span < 1e-12) continue;
    // Relative to individual signal RMS: rejects strong transients without relying on units.
    let avg=0;for(let j=0;j<s.length;j++)avg+=s[j];avg/=s.length;
    let energy=0;for(let j=0;j<s.length;j++)energy+=(s[j]-avg)**2;
    const rms=Math.sqrt(energy/s.length);
    if (!(rms>0) || span/rms>28)continue;
    const stride=Math.max(1,Math.floor(rate/256));
    const y=[];for(let j=0;j<s.length;j+=stride)y.push(s[j]-avg);
    const fs=rate/stride, n=y.length;
    if(n<128)continue;
    const hann=y.map((v,j)=>v*(0.5-0.5*Math.cos(2*Math.PI*j/(n-1))));
    const bands={theta:0,alpha:0,beta:0};
    for(let hz=4;hz<=30;hz++) {
      const w=2*Math.PI*hz/fs,co=2*Math.cos(w);let a=0,b=0;
      for(const v of hann){const c=v+co*a-b;b=a;a=c;}
      const p=Math.max(0,a*a+b*b-co*a*b);
      if(hz<8)bands.theta+=p;else if(hz<13)bands.alpha+=p;else bands.beta+=p;
    }
    const total=bands.theta+bands.alpha+bands.beta;
    if (!(total>0)) continue;
    ratios.push(Math.log((bands.beta+total*1e-8)/(bands.alpha+bands.theta+total*1e-8)));
    for(const k of Object.keys(bands))bins[k].push(bands[k]/total);
  }
  if (ratios.length<2)return {ok:false,reason:'有效通道或连续 4 秒信号不足，或存在明显异常'};
  ratios.sort((a,b)=>a-b);const mid=ratios.length>>1;
  const raw=ratios.length%2?ratios[mid]:(ratios[mid-1]+ratios[mid])/2;
  const proportions=Object.fromEntries(Object.entries(bins).map(([k,v])=>[k,+(100*v.reduce((a,b)=>a+b,0)/v.length).toFixed(1)]));
  return {ok:true,raw,channels:ratios.length,proportions,method:'relative-beta/(theta+alpha)'};
}
export function focusScore(raw, relaxed, tasked) {
  const gap=tasked-relaxed;
  if (!Number.isFinite(raw)||!Number.isFinite(gap)||gap<0.08) return null;
  return Math.round(Math.max(0,Math.min(100,100*(raw-relaxed)/gap)));
}
export function robustMean(values){
  if(!values?.length)return null;
  const v=values.filter(Number.isFinite).sort((a,b)=>a-b);
  if(v.length<8)return null;
  const n=Math.floor(v.length*0.15), a=v.slice(n,v.length-n);
  return a.reduce((s,x)=>s+x,0)/a.length;
}
