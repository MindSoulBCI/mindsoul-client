import { afterEach, describe, expect, it, vi } from 'vitest';
import { withDeadline, applyRecordingState, beginRecordingCommand, confirmRecordingCommand } from './async-control.js';
import { applyPyProtocolMessage } from './app-state.js';
afterEach(() => vi.useRealTimers());
describe('recording acknowledgement recovery', () => {
  it('releases a request that never returns, without inventing its recording state', async () => {
    vi.useFakeTimers();
    const pending = withDeadline(new Promise(() => {}), 12000);
    const rejected = expect(pending).rejects.toThrow('状态待确认');
    await vi.advanceTimersByTimeAsync(12000); await rejected;
    expect(vi.getTimerCount()).toBe(0);
  });
  it('clears its timeout after a normal acknowledgement', async () => {
    vi.useFakeTimers();
    expect(await withDeadline(Promise.resolve({ manualRecording: true }))).toEqual({ manualRecording: true });
    expect(vi.getTimerCount()).toBe(0);
  });
  it('recovers the current file and start time from backend status', () => {
    const state = { recordingUnknown: true };
    applyRecordingState(state, { manualRecording: true, manualFilePath: 'manual.bdf', manualStartedAt: 123 });
    expect(state).toMatchObject({ isRecording: true, recordingUnknown: false, recordingFilePath: 'manual.bdf', recordingStartTime: 123 });
  });
  it('does not allow delayed polling to undo a successful start', () => {
    const state = { isRecording: true, recordingConfirmedAt: 2000, recordingBusy: false, selectedEegProfileId: 'offline_replay' };
    applyPyProtocolMessage(state, { kind: 'response', path: '/bci/replay/status', ts: 1000, payload: { status: 'streaming', replay: {}, recordingStatus: { manualRecording: false } } });
    expect(state.isRecording).toBe(true);
    state.recordingBusy = true;
    applyPyProtocolMessage(state, { kind: 'response', path: '/bci/replay/status', ts: 3000, payload: { status: 'streaming', replay: {}, recordingStatus: { manualRecording: false } } });
    expect(state.isRecording).toBe(true);
  });
});

describe('backend recording events and command races', () => {
  const event = (manual, ts, extra = {}) => ({kind:'request', path:manual?'/bci/recording/started':'/bci/recording/stopped', ts, payload:{recordingStatus:{manualRecording:manual, ...extra}}});
  it('unlocks start and stop from backend events without waiting for invoke replies', () => {
    const state = { recordingConfirmedAt:0, isRecording:false };
    const start = beginRecordingCommand(state, 'start');
    applyPyProtocolMessage(state, event(true, 1000, {manualFilePath:'one.bdf', manualStartedAt:900}));
    expect(state).toMatchObject({isRecording:true, recordingBusy:false, recordingUnknown:false, recordingConfirmedVersion:start, recordingFilePath:'one.bdf'});
    const stop = beginRecordingCommand(state, 'stop');
    applyPyProtocolMessage(state, event(false, 2000));
    expect(state).toMatchObject({isRecording:false, recordingBusy:false, recordingConfirmedVersion:stop});
    expect(confirmRecordingCommand(state, start, {manualRecording:true})).toBe(false);
    expect(state.isRecording).toBe(false);
  });
  it('keeps stop pending when an older start acknowledgement arrives', () => {
    const state = { recordingConfirmedAt:0 };
    const start = beginRecordingCommand(state, 'start');
    applyPyProtocolMessage(state, event(true, 1000));
    beginRecordingCommand(state, 'stop');
    expect(confirmRecordingCommand(state, start, {manualRecording:true})).toBe(false);
    applyPyProtocolMessage(state, event(true, 1500));
    expect(state.recordingBusy).toBe(true);
    expect(state.recordingOperation).toBe('stop');
  });
  it('handles automatic EOF file closure and keeps the saved artifact', () => {
    const state={isRecording:true, recordingConfirmedAt:0};
    applyPyProtocolMessage(state, {path:'/bci/recording/stopped',ts:3000,payload:{manualRecording:false,artifact:{filePath:'eof.bdf'}}});
    expect(state).toMatchObject({isRecording:false,recordingFilePath:'eof.bdf',recordingUnknown:false});
  });
  it('registers the deadline before dispatching the bridge call', async () => {
    vi.useFakeTimers();
    let armed = false;
    await withDeadline(() => { armed = vi.getTimerCount() === 1; return {manualRecording:true}; });
    expect(armed).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });
});
