import {describe,it,expect} from 'vitest';
import {intentSchedule,IntentGallery} from './intent-gallery.js';
describe('intent gallery schedule',()=>{
 it('balances four classes independently in each block',()=>{const rows=intentSchedule([26,95,94,80],12);expect(rows).toHaveLength(48);for(let i=0;i<12;i++)expect(rows.slice(i*4,i*4+4).map(r=>r.target).sort()).toEqual([26,80,94,95]);expect(rows[47].trial).toBe(48);});
 it('rejects invalid repeat counts',()=>{for(const n of [0,1,2.5,101,NaN])expect(()=>intentSchedule([26,95],n)).toThrow();});
 it('records key only after the advance gate',async()=>{let calls=0;const vm={running:true,phase:'image',emit(){calls++;}};await IntentGallery.methods.advance.call(vm);expect(calls).toBe(0);});
});
import {compile} from 'vue';
import {vi} from 'vitest';
it('compiles the complete operator and stimulus template',()=>{expect(typeof compile(IntentGallery.template)).toBe('function');});
it('records a single accepted advance and blocks a second in-flight key',async()=>{
 let resolve;const pending=new Promise(r=>resolve=r),events=[];
 const c={running:true,phase:'advance',arming:false,index:0,plan:[{},{}],async emit(type){events.push(type);if(type==='ADVANCE_KEY')await pending;},async next(){},async stop(){throw Error('unexpected stop');}};
 const first=IntentGallery.methods.advance.call(c);await IntentGallery.methods.advance.call(c);expect(events).toEqual(['ADVANCE_KEY']);resolve();await first;expect(events).toEqual(['ADVANCE_KEY','TRIAL_END']);expect(c.index).toBe(1);
});
it('cancellation invalidates pending rendering and preserves the stopped recording',async()=>{
 const calls=[];const c={locked:true,preparing:false,generation:4,state:'running',phase:'image',currentImage:'picture',events:[],host:{collectionActive:{task:'intent-gallery'},async finishCollection(...a){calls.push(a);}},async emit(type,row){calls.push([type,row]);}};
 await IntentGallery.methods.stop.call(c,'退出');expect(c.generation).toBe(5);expect(c.state).toBe('stopped');expect(c.currentImage).toBe('');expect(calls[1][0]).toBe('intent-gallery');expect(calls[1][1]).toBe('aborted');
});
it('closes an owned recording when backend preparation fails before running',async()=>{
 const finish=vi.fn();const c={locked:false,preparing:false,generation:0,host:{collectionActive:{task:'intent-gallery'},finishCollection:finish},async emit(){}};await IntentGallery.methods.stop.call(c,'开始失败');expect(finish).toHaveBeenCalledWith('intent-gallery','aborted',expect.anything(),undefined);expect(c.state).toBe('stopped');
});
