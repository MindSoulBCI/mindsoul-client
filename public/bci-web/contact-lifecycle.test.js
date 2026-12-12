import { beforeAll, afterEach, expect, it, vi } from 'vitest';
import * as vue from 'vue';
import { contactReadMessage } from './contact-quality.js';
import { applyPyProtocolMessage } from './app-state.js';
let options;
beforeAll(async () => {
  globalThis.Vue = { ...vue, createApp: value => { options=value; return { mount() {} }; } };
  await import('./app.js');
});
afterEach(() => vi.useRealTimers());

it('connecting hardware starts real monitoring without reading contact quality', async () => {
  const state={ hasBridge:true, pyDeviceStatus:'disconnected', pyConnected:true,
    applyDeviceConfiguration:vi.fn().mockResolvedValue(true), resetImpedanceState:vi.fn(),
    requestProtocol:vi.fn().mockResolvedValue({kind:'response'}),
    stopImpedanceMonitor:vi.fn(), refreshImpedance:vi.fn(), startImpedanceMonitor:vi.fn(),startStream:vi.fn().mockResolvedValue(true) };
  await options.methods.connectPyDevice.call(state);
  expect(state.eegStage).toBe('acquisition');expect(state.startStream).toHaveBeenCalledWith(false);expect(state.refreshImpedance).not.toHaveBeenCalled();
  expect(state.startImpedanceMonitor).not.toHaveBeenCalled();
});

it('failed contact read clears permission and stops retries', async () => {
  const state={contactPolicyApplied:true,contactQuietConfirmed:true,hasBridge:true,
    pyCapabilities:{impedance:true},pyConnected:true,eegStage:'acquisition',impedanceOpen:true,
    tauriGlobal:{core:{invoke:vi.fn().mockResolvedValue({kind:'error',payload:{message:'厂家检测未返回'}})}},
    createEnvelope:()=>({}),stopImpedanceMonitor:vi.fn(),formatError:e=>e.message,
    impedanceSummary:{passed:true},impedanceUpdatedAt:12};
  await options.methods.refreshImpedance.call(state);
  expect(state.contactPolicyApplied).toBe(false);expect(state.impedanceSummary.passed).toBe(false);
  expect(state.stopImpedanceMonitor).toHaveBeenCalled();expect(state.impedanceUpdatedAt).toBe(0);
});

it('an unconfirmed operator cannot start a polling timer', () => {
  vi.useFakeTimers();
  const state={contactPolicyApplied:false,contactQuietConfirmed:true,stopImpedanceMonitor:vi.fn()};
  options.methods.startImpedanceMonitor.call(state);
  expect(vi.getTimerCount()).toBe(0);
});

it('all-unknown SDK results stop automatic retries and provide raw evidence without passing', async () => {
  vi.useFakeTimers();
  const summary={total:2,unknown:2,requiredTotal:2,requiredUnknown:2,passed:false};
  const diagnostics={reason:'channel_names_unmatched',rawReturn:{entries:[{key:'CH01',value:'好'}]}};
  const state={contactPolicyApplied:true,contactQuietConfirmed:true,hasBridge:true,pyCapabilities:{impedance:true},
    pyConnected:true,eegStage:'acquisition',impedanceOpen:true,createEnvelope:()=>({}),stopImpedanceMonitor:vi.fn(),formatError:e=>e.message,
    tauriGlobal:{core:{invoke:vi.fn().mockResolvedValue({kind:'response',path:'/bci/device/impedance',
      payload:{impedance:{channels:[],summary,diagnostics,updatedAt:Date.now()}}})}}};
  await options.methods.refreshImpedance.call(state);
  expect(state.impedanceSummary.passed).toBe(false);
  expect(state.impedanceDiagnostics).toEqual(diagnostics);
  expect(state.impedanceMessage).toContain('通道名');
  expect(state.stopImpedanceMonitor).toHaveBeenCalled();
  options.methods.startImpedanceMonitor.call(state);
  expect(vi.getTimerCount()).toBe(0);
});

it('diagnostic EEG cannot appear as accepted contact or enable recording', () => {
  const state={diagnosticPreview:true,hasBridge:true,pyDeviceStatus:'streaming',
    impedanceSummary:{passed:false},impedanceRequired:true};
  expect(options.computed.impedancePassed.call(state)).toBe(false);
  expect(options.computed.canStartRecording.call(state)).toBe(false);
  applyPyProtocolMessage(state,{kind:'response',path:'/bci/stream/stop',payload:{diagnosticPreview:false}});
  expect(state.diagnosticPreview).toBe(false);
  expect(state.pyStreaming).toBe(false);
});

it('diagnostic entry requires all unknown results and an idle healthy hardware connection', () => {
  const state={hasBridge:true,selectedEegProfileId:'boruien_eeg32pro',pyDeviceStatus:'connected',
    contactPolicyApplied:true,contactQuietConfirmed:true,impedanceSummary:{total:32,unknown:32}};
  expect(options.computed.canStartDiagnosticPreview.call(state)).toBe(true);
  state.pySdkPendingOperation=true;
  expect(options.computed.canStartDiagnosticPreview.call(state)).toBe(false);
  state.pySdkPendingOperation=false;state.impedanceSummary.unknown=31;
  expect(options.computed.canStartDiagnosticPreview.call(state)).toBe(false);
  state.impedanceSummary.unknown=32;state.selectedEegProfileId='neuracle_w3_parrot32';
  expect(options.computed.canStartDiagnosticPreview.call(state)).toBe(false);
});

it('contact messages distinguish missing data, bad contact and genuine stability waiting', () => {
  expect(contactReadMessage({total:32,unknown:32},{reason:'empty_return'})).toContain('空数据');
  expect(contactReadMessage({total:32,unknown:1,requiredUnknown:1},{})).toContain('未知');
  expect(contactReadMessage({total:32,unknown:0,requiredPoor:1},{})).toContain('红色');
  expect(contactReadMessage({total:32,unknown:0,requiredPoor:0}, {},2)).toContain('2/3');
  expect(contactReadMessage({total:32,unknown:0,requiredPoor:0,sdkAggregateUnresolved:true}, {},0)).toContain('厂家仍报告失败');
});

it('explicit risk confirmation opens the gate without changing the failed result', async () => {
  expect(options.computed.contactGateReady.call({impedancePassed:false,contactOverrideEnabled:true,impedanceRequired:true})).toBe(true);
  const startStream=vi.fn().mockResolvedValue(true);
  const state={canBypassContact:true,contactOverrideBusy:false,selectedEegProfileId:'boruien_eeg32pro',
    stopImpedanceMonitor:vi.fn(),createEnvelope:(_target,path,payload)=>({path,payload}),startStream,
    tauriGlobal:{core:{invoke:vi.fn().mockResolvedValue({kind:'response',path:'/bci/device/contact-override',
      payload:{contactOverride:{enabled:true,confirmedAt:123},status:'connected',connected:true}})}},formatError:e=>e.message};
  expect(await options.methods.continueWithContactOverride.call(state)).toBe(true);
  expect(state.contactOverrideEnabled).toBe(true);
  expect(state.contactOverrideConfirmedAt).toBe(123);
  expect(startStream).toHaveBeenCalledWith(false);
});

it.each(['neuracle_w3_parrot32','neuracle_neusenw'])('%s bypass requires confirmation that impedance mode was exited', (profile) => {
  const base={hasBridge:true,pyConnected:true,contactOverrideAcknowledged:true,selectedEegProfileId:profile,isExternalNeuracle:true,
    contactCollectionActive:false,impedanceBusy:false,contactPolicyBusy:false,contactOverrideBusy:false,
    pySdkPendingOperation:false,pyContactReadFaulted:false};
  expect(options.computed.canBypassContact.call({...base,ponyModeExited:false})).toBe(false);
  expect(options.computed.canBypassContact.call({...base,ponyModeExited:true})).toBe(true);
});

it('risk bypass cannot start device acquisition from offline replay', async()=>{
  const s={canBypassContact:true,isReplayDevice:true,selectedEegProfileId:'offline_replay',startStream:vi.fn()};
  expect(await options.methods.continueWithContactOverride.call(s)).toBe(false);
  expect(s.startStream).not.toHaveBeenCalled();expect(s.impedanceMessage).toContain('实时采集');
});
it('hardware start clears historical curves and requires device data without a fallback', async()=>{
  const {createWaveformBuffer}=await import('./waveform.js');
  const s={hasBridge:true,pyConnected:true,isReplayDevice:false,impedanceRequired:true,contactGateReady:true,
    liveWaveformBuffer:createWaveformBuffer(),waveformBuffer:{channels:[[999]]},eegDataMode:'live',
    stopImpedanceMonitor:vi.fn(),renderWave:vi.fn(),startImpedanceMonitor:vi.fn(),updateDisplayFiltering:vi.fn(),
    requestProtocol:vi.fn(async()=>{s.pyStreaming=true;return {kind:'response'};})};
  expect(await options.methods.startStream.call(s,false)).toBe(true);
  expect(s.requestProtocol).toHaveBeenCalledWith('py','/bci/stream/start',{requireHardware:true},expect.any(Function));
  expect(s.waveformBuffer.channels).toEqual([]);expect(s.waveformMeta).toContain('等待设备真实数据');
  expect(options.methods.generateMockEegChunk).toBeUndefined();expect(options.methods.startMockStream).toBeUndefined();
});
it('hardware frame acceptance preserves acquired samples after risk override', async()=>{
  const {createWaveformBuffer}=await import('./waveform.js');
  const s={selectedEegProfileId:'boruien_eeg32pro',contactOverrideEnabled:true,liveWaveformBuffer:createWaveformBuffer(),
    eegLastSeq:null,eegLastFrameAt:0,eegFrameIntervals:[],waveformRevision:0,waveRenderPending:true,eegDataMode:'live'};
  const data=[[6.3,-2.4,19.1],[43.2,-87.1,11]];
  options.methods.acceptLiveFrame.call(s,{dataSource:'boruien_eeg32pro',samplingRate:2000,seq:7,data},false);
  expect(s.liveWaveformBuffer.channels).toEqual(data);
  expect(s.pyDataSource).toBe('boruien_eeg32pro');
  const reject=vi.fn();s.rejectLiveSource=reject;
  options.methods.acceptLiveFrame.call(s,{dataSource:'simulator',seq:8,data:[[100]]},false);
  expect(reject).toHaveBeenCalled();expect(s.liveWaveformBuffer.channels).toEqual(data);
});


it('never falls back to the averaged preview when the raw display channel has not arrived',()=>{
  const s={isEnvelope:()=>true,acceptLiveFrame:vi.fn(),rawMonitorSeen:false};
  options.methods.handleProtocolMessage.call(s,{id:'old-preview',kind:'announce',path:'/bci/eeg/preview',payload:{dataSource:'boruien_eeg32pro',data:[[1,2]]}});
  expect(s.acceptLiveFrame).not.toHaveBeenCalled();
});
