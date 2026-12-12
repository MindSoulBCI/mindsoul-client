import {describe,it,expect,vi} from 'vitest';
import {IMAGE32_REAL,modelChannelCoverage} from './model-channel-coverage.js';
import {PLATFORM_TASKS,receiptSummary,taskIntegrationMixin} from './task-catalog.js';
describe('platform task integration',()=>{
 it('exposes seven top-level entries with MI inside humanoid collection without duplicate routes',()=>{expect(PLATFORM_TASKS.some(t=>t.id==='mi')).toBe(false);expect(PLATFORM_TASKS.some(t=>t.id==='humanoid')).toBe(true);expect(PLATFORM_TASKS).toHaveLength(7);expect(new Set(PLATFORM_TASKS.map(t=>t.id)).size).toBe(7);});
 it('reports confirmed settlement instead of a fabricated statistics label',()=>{
  expect(receiptSummary({brain_token_usage:{billable_brain_tokens:1024},brain_token_billing:{applied:true,billingEnabled:true,amount:1024}})).toContain('已消费 1,024');
  expect(receiptSummary({brain_token_usage:{available:false,message:'服务离线'}})).toBe('服务离线');
  expect(receiptSummary({usage_mode:'test'})).toBe('等待 Token 结算');
 });
 it('defaults each task to formal metering independently',()=>{
  const computed=taskIntegrationMixin.computed;
  expect(computed.currentUsageMode.call({taskUsageModes:{MI:'meter'},usageTaskType:'SSVEP'})).toBe('meter');
  expect(computed.currentUsageMode.call({taskUsageModes:{MI:'meter'},usageTaskType:'MI'})).toBe('meter');
 });
 it('switches only the selected task and clears its old receipt',async()=>{
  const invoke=vi.fn().mockResolvedValue({usageMode:'meter'});
  const ctx={usageModeLocked:false,usageTaskType:'MI',usageModeBusy:false,taskUsageModes:{SSVEP:'test'},taskReceipts:{MI:{}},tokenReceipt:{},tauriGlobal:{core:{invoke}},currentUsageMode:'meter'};
  await taskIntegrationMixin.methods.changeUsageMode.call(ctx,{target:{value:'meter'}});
  expect(ctx.taskUsageModes).toEqual({MI:'meter',SSVEP:'test'});expect(ctx.tokenReceipt).toBeNull();expect(ctx.usageModeBusy).toBe(false);
 });
 it('clears old predictions after a model request fails',async()=>{
  const ctx={taskCanPredict:true,taskBusy:false,taskError:'',taskResult:{label:'old'},paradigmPage:'emotion',pyStreaming:true,taskIsRobot:false,remoteTaskType:'EMOTION',taskWindowSeconds:10,taskRequest:vi.fn().mockRejectedValue(new Error('模型服务不可用')),formatError:e=>e.message,recordModelWindow:vi.fn(async()=>{}),finishCollection:vi.fn(async()=>{}),collectionEvent:vi.fn(async()=>{})};
  await taskIntegrationMixin.methods.taskPredict.call(ctx);expect(ctx.taskResult).toBeNull();expect(ctx.taskError).toBe('模型服务不可用');expect(ctx.taskBusy).toBe(false);
 });
});
it('a failed settlement remains visible only on its own task',()=>{
 const ctx={usageTaskType:'MI',taskReceipts:{},tokenReceipt:null,tokenError:'previous MI error'};
 const apply=receipt=>taskIntegrationMixin.methods.applyTokenReceipt.call(ctx,receipt);
 apply({task_type:'SSVEP',brain_token_usage:{available:true}});
 expect(ctx.tokenError).toBe('previous MI error');expect(ctx.tokenReceipt).toBeNull();
 apply({task_type:'MI',brain_token_usage:{available:false,message:'余额不足'}});
 expect(ctx.tokenError).toBe('余额不足');
 apply({task_type:'MI',brain_token_usage:{available:true},brain_token_billing:{applied:true}});
 expect(ctx.tokenError).toBe('');
})
it('clears a stale service error after the server is enabled',async()=>{
 const ctx={hasBridge:true,usageTaskType:'EEG_TEXT',taskUsageModes:{},tokenError:'未启用',tauriGlobal:{core:{invoke:async()=>({usageMode:'meter'})}},formatError:String};await taskIntegrationMixin.methods.loadUsageMode.call(ctx);expect(ctx.tokenError).toBe('');
});
it('does not show a slow service check error in a different task',async()=>{
 let reject;const pending=new Promise((_,r)=>reject=r);const ctx={hasBridge:true,usageTaskType:'EEG_TEXT',taskUsageModes:{},tokenError:'',tauriGlobal:{core:{invoke:()=>pending}},formatError:String};const promise=taskIntegrationMixin.methods.loadUsageMode.call(ctx);ctx.usageTaskType='EMOTION';reject('文字服务失败');await promise;expect(ctx.tokenError).toBe('');
});
it('keeps intent collection separate from both image models and enforces the selected channel count',()=>{
 const {imageCollectionMode,imagePredictionMode}=taskIntegrationMixin.data();
 expect(imageCollectionMode).toBe('intent');expect(imagePredictionMode).toBe('local32');
 expect(PLATFORM_TASKS.some(task=>task.id==='intent-gallery')).toBe(false);
 const ctx={paradigmPage:'eeg-image',imagePredictionMode,isImage32:true,liveWaveformBuffer:{labels:IMAGE32_REAL}};
 ctx.remoteTaskType=taskIntegrationMixin.computed.remoteTaskType.call(ctx);
 expect(ctx.remoteTaskType).toBe('EEG_IMAGE');
 expect(taskIntegrationMixin.computed.taskInputMismatch.call(ctx)).toBe('');
 expect(taskIntegrationMixin.computed.taskInputMismatch.call({...ctx,liveWaveformBuffer:{labels:IMAGE32_REAL.slice(1)}})).toContain('Fp1');
 ctx.imagePredictionMode='remote63';ctx.isImage32=false;
 expect(taskIntegrationMixin.computed.taskInputMismatch.call(ctx)).toContain('63');
 ctx.liveWaveformBuffer.labels=Array(63);
 expect(taskIntegrationMixin.computed.taskInputMismatch.call(ctx)).toBe('');
});

it.each([
 ['eeg-text','EEG_TEXT','local32',10],
 ['eeg-image','EEG_IMAGE','local32',1],
 ['eeg-image','EEG_IMAGE','remote63',1],
 ['emotion','EMOTION','local32',30],
])('displays the %s model result after confirmed model receipt',async (page,type,variant,seconds)=>{
 const prediction={label:'fixture-result',brain_token_billing:{billingEnabled:true,applied:true}};
 const ctx={taskCanPredict:true,taskIsRobot:false,isImage32:page==='eeg-image'&&variant==='local32',paradigmPage:page,remoteTaskType:type,
  imagePredictionMode:variant,taskWindowSeconds:seconds,pyStreaming:true,pyDataSource:'replay',
  taskRequest:vi.fn(async()=>prediction),recordModelWindow:vi.fn(async()=>{}),beginCollection:vi.fn(async()=>{}),
  collectionEvent:vi.fn(async()=>{}),finishCollection:vi.fn(async()=>{}),formatError:e=>e.message};
 await taskIntegrationMixin.methods.taskPredict.call(ctx);
 expect(ctx.taskRequest).toHaveBeenCalledExactlyOnceWith('/bci/model/predict',{
  taskType:type,imageVariant:variant,windowSeconds:seconds,
 });
 expect(ctx.taskResult).toBe(prediction);
 expect(ctx.finishCollection).toHaveBeenCalledWith('model-'+page,'completed',{error:''});
});

it('resolves the leading candidate on the website and shows distinct sample/live labels',()=>{
 const computed=taskIntegrationMixin.computed;
 const ctx={taskResult:{imageInputMode:'server_sample',candidates:[{sample_index:8,score:.4,stimulus_image_url:'/eeg-image/stimulus/8'}]}};
 expect(computed.taskResultImage.call(ctx)).toBe('https://mindsoul.cn/eeg-image/stimulus/8');
 expect(computed.taskResultText.call(ctx)).toContain('内置样例');
 ctx.taskResult.imageInputMode='live_window';
 expect(computed.taskResultText.call(ctx)).toContain('实时 EEG');
 expect(modelChannelCoverage(IMAGE32_REAL).find(m=>m.model==='文字模型').missing).toEqual(['Fz']);
});
