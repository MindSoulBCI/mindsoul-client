import { describe, expect, it, vi } from 'vitest';
import { workflowMixin } from './workflow.js';
import { applyPyProtocolMessage } from './app-state.js';

function app() {
  const a = { ...workflowMixin.data(), pyConnected: true, pyStreaming: true, isRecording: true,
    miWB: { active: true }, miPause: vi.fn(), getRecordingStatus: vi.fn(), miBusy: false, workflowLocked: false, formatError: e => e.message,
    stopImpedanceMonitor: vi.fn(), miStopOnline: vi.fn(), resetImpedanceState: vi.fn(),
    refreshImpedance: vi.fn(), startImpedanceMonitor: vi.fn() };
  for (const [key, fn] of Object.entries(workflowMixin.methods)) a[key] = fn.bind(a);
  a.miStop = vi.fn(async () => { a.miWB.active = false; });
  a.stopRecording = vi.fn(async () => { a.isRecording = false; });
  a.stopStream = vi.fn(async () => { a.pyStreaming = false; return true; });
  a.requestProtocol = vi.fn(async () => { a.pyConnected = false; return { kind: 'response' }; });
  return a;
}

describe('EEG workflow transitions', () => {
  it('routes optional checks to the acquisition drawer without terminating work',async()=>{
    const a=app();a.toggleImpedancePanel=vi.fn().mockResolvedValue(false);
    expect(await a.returnEegStep('contact')).toBe(false);expect(a.toggleImpedancePanel).toHaveBeenCalledOnce();
    expect(a.stopRecording).not.toHaveBeenCalled();expect(a.stopStream).not.toHaveBeenCalled();
  });
  it('disconnects only after acquisition is closed before returning to device choice', async () => {
    const a = app();
    a.requestProtocol = vi.fn(async () => { expect(a.pyStreaming || a.isRecording).toBe(false); a.pyConnected = false; return { kind: 'response' }; });
    expect(await a.returnEegStep('device')).toBe(true);
    expect(a.eegStage).toBe('device');
    expect(a.refreshImpedance).not.toHaveBeenCalled();
  });
  it('keeps the connected device selected when disconnect fails', async () => {
    const a = app(); a.eegStage = 'acquisition'; a.requestProtocol = vi.fn(async () => ({ kind: 'error' }));
    expect(await a.returnEegStep('device')).toBe(false);
    expect(a.eegStage).toBe('acquisition');
  });
  it('does not register any pass-to-navigation gate',()=>{
    expect(workflowMixin.watch.impedancePassed).toBeUndefined();
  });
  it('shows monitoring and starts the real source on an existing connected session',async()=>{
    const a=app();a.pyStreaming=false;a.eegStage='device';a.startStream=vi.fn();
    await workflowMixin.watch.pyConnected.call(a,true);
    expect(a.eegStage).toBe('acquisition');expect(a.impedanceOpen).toBe(false);expect(a.startStream).toHaveBeenCalledWith(false);
    expect(a.refreshImpedance).not.toHaveBeenCalled();
  });
  it('returns to device choice on device loss', () => {
    const a = app(); a.eegStage = 'acquisition';
    workflowMixin.watch.pyConnected.call(a, false);
    expect(a.eegStage).toBe('device'); expect(a.impedanceOpen).toBe(false);
  });
  it('pauses MI and ends online feedback before changing training pages', async () => {
    const a = app(); a.paradigmPage = 'mi'; a.miPause = vi.fn();
    await a.openParadigm('ssvep');
    expect(a.miPause).toHaveBeenCalled(); expect(a.miStopOnline).toHaveBeenCalled();
    expect(a.paradigmPage).toBe('ssvep');
  });
  it('does not invent streaming state when start response says acquisition stopped', () => {
    const a = { pyConnected: true, pyDeviceStatus: 'connected' };
    applyPyProtocolMessage(a, { path: '/bci/stream/start', kind: 'response', payload: { status: 'connected', streaming: false } });
    expect(a.pyStreaming).toBe(false); expect(a.pyDeviceStatus).toBe('connected');
  });
  it('clears stale contact colors when a device snapshot is invalidated', () => {
    const a = { impedanceChannels: [{ channel: 'C3', level: 'good' }] };
    applyPyProtocolMessage(a, { path: '/bci/device/status', kind: 'response', payload: { contactQuality: null } });
    expect(a.impedanceChannels).toEqual([]);
  });
});

it('writes the old task end marker before switching task identity',async()=>{
 const a=app();a.miWB={active:false};a.paradigmPage='humanoid';a.taskRunning=true;
 let finish;const recorded=[];
 a.taskStopCollection=vi.fn(async()=>{recorded.push(a.paradigmPage);await new Promise(resolve=>{finish=resolve;});a.taskRunning=false;});
 const changing=a.openParadigm('emotion');
 expect(a.paradigmPage).toBe('humanoid');expect(recorded).toEqual(['humanoid']);
 finish();await changing;expect(a.paradigmPage).toBe('emotion');
});
it('keeps the active task selected while model inference is busy',async()=>{
 const a=app();a.paradigmPage='eeg-image';a.taskBusy=true;
 await a.openParadigm('choose');expect(a.paradigmPage).toBe('eeg-image');expect(a.miStopOnline).not.toHaveBeenCalled();
});
it('awaits reading task completion before entering another task',async()=>{
 const a=app();a.miWB={active:false};a.paradigmPage='eeg-text';a.textTaskRunning=true;
 let finish;a.textTaskStop=vi.fn(()=>new Promise(resolve=>{finish=resolve;}));
 const changing=a.openParadigm('mi');expect(a.paradigmPage).toBe('eeg-text');finish();await changing;expect(a.paradigmPage).toBe('humanoid');expect(a.taskMode).toBe('collection');
});
