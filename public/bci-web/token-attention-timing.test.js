import {describe,it,expect,vi} from 'vitest';
import {evaluateDisplayTiming} from './ssvep-display-timing.js';
import {attentionMixin} from './attention-mixin.js';
import fs from 'node:fs';import vm from 'node:vm';
describe('display timing',()=>{
 it('accepts a stable monitor and reports measurable dropouts',()=>{
  expect(evaluateDisplayTiming(Array(60).fill(1000/60),60).message).toBe('');
  const bad=Array(60).fill(1000/60);bad[20]=90;
  const r=evaluateDisplayTiming(bad,60);expect(r.message).toContain('90.0 ms');expect(r.stats.maxFrameIntervalMs).toBe(90);
 });
 it('does not accept a stable 30 Hz frame loop as a 60 Hz monitor',()=>expect(evaluateDisplayTiming(Array(60).fill(1000/30),60).message).not.toBe(''));
});
it('installs its observer on the document before the root element exists',()=>{
 const observed=[];const document={readyState:'loading',documentElement:null,addEventListener:vi.fn()};
 vm.runInNewContext(fs.readFileSync('public/bci-web-entry.js','utf8'),{window:{},document,MutationObserver:class{observe(node){observed.push(node)}}});
 expect(observed).toEqual([document]);
});
it('routes V1 through native prediction rather than a second frontend billing call',async()=>{
 const a={...attentionMixin.data(),attentionRunning:true,pyStreaming:true,activeTab:'paradigm',paradigmPage:'attention',attentionChannel:'Fp1',taskRequest:vi.fn(async()=>({model:'Mindsoul-Attention-V1',valid:true,score:73,channel:'Fp1'})),collectionEvent:vi.fn(async()=>{}),reportAttentionUsage:vi.fn()};
 await attentionMixin.methods.attentionOnFrame.call(a);
 expect(a.attentionScore).toBe(73);expect(a.reportAttentionUsage).not.toHaveBeenCalled();expect(a.taskRequest).toHaveBeenCalledWith('/bci/attention/predict',{taskType:'ATTENTION',channel:'Fp1'});
});
