import { describe, expect, it, vi } from 'vitest';
import { replayDeviceMixin } from './replay-device.js';
import { applyPyProtocolMessage, createInitialState } from './app-state.js';

describe('offline replay UI', () => {
  it('reconciles EOF recording status and preserves the export path', () => {
    const state = { ...createInitialState(), isRecording:true, recordingFilePath:'test.bdf' };
    applyPyProtocolMessage(state, { kind:'announce', path:'/bci/device/status_changed', payload:{
      status:'connected',connected:true,streaming:false,deviceProfileId:'offline_replay',
      replay:{testOnly:true},recordingStatus:{manualRecording:false},contactQuality:null,
    } });
    expect(state.isRecording).toBe(false);
    expect(state.pyStreaming).toBe(false);
    expect(state.impedanceSummary.passed).toBe(false);
    expect(state.recordingFilePath).toBe('test.bdf');
    expect(state.exportStatus).toBe('已保存');
  });
  it('imports a selected file in ordered bounded blocks, then configures its local path', async () => {
    const bytes=new Uint8Array(128*1024+11).map((_,i)=>i%256);
    const file={name:'test.bdf',size:bytes.length,slice:(a,b)=>({arrayBuffer:async()=>bytes.slice(a,b).buffer})};
    const requests=[];
    const state={...replayDeviceMixin.data(),deviceConfigLocked:false,formatError:e=>e.message,
      replayCall:vi.fn(async(action,p)=>{requests.push({action,...p});return action==='upload-start'?{uploadId:'one'}:action==='upload-finish'?{filePath:'local/test.bdf'}:{};})};
    const event={target:{files:[file],value:'selected'}};
    await replayDeviceMixin.methods.importReplayFile.call(state,event);
    expect(requests.map(r=>r.action)).toEqual(['upload-start','upload-chunk','upload-chunk','upload-finish']);
    expect(requests[1].offset).toBe(0);expect(requests[2].offset).toBe(128*1024);
    expect(Buffer.concat(requests.filter(r=>r.action==='upload-chunk').map(r=>Buffer.from(r.data,'base64')))).toEqual(Buffer.from(bytes));
    expect(state.replaySettings.filePath).toBe('local/test.bdf');
    expect(state.replayUploading).toBe(false);expect(event.target.value).toBe('');
  });
  it('failed imports cancel their staged copy and keep the selected source unchanged', async () => {
    const file={name:'bad.csv',size:10,slice:()=>({arrayBuffer:async()=>new Uint8Array(10).buffer})};
    const state={...replayDeviceMixin.data(),deviceConfigLocked:false,formatError:e=>e.message,
      replayCall:vi.fn(async(action)=>{if(action==='upload-start')return{uploadId:'one'};if(action==='upload-chunk')throw Error('failed');return{};})};
    await replayDeviceMixin.methods.importReplayFile.call(state,{target:{files:[file],value:'x'}});
    expect(state.replayCall).toHaveBeenLastCalledWith('upload-cancel',{uploadId:'one'});
    expect(state.replaySettings.filePath).toBe('');expect(state.replayMessage).toBe('failed');
  });
});

describe('device selector recovery', () => {
  it('synchronizes the virtual device from status even when the first list request failed', () => {
    const state={...createInitialState(),selectedEegProfileId:'boruien_eeg32pro',deviceConfigHydrated:false,
      deviceSelectionDirty:false,replaySettings:{sourceMode:'demo',samplingRate:500},impedanceOpen:false};
    applyPyProtocolMessage(state,{kind:'response',path:'/bci/device/status',payload:{
      deviceProfileId:'offline_replay',deviceName:'离线回放虚拟设备',status:'disconnected',
      deviceConfig:{sourceMode:'file',filePath:'D:/EEG/source.bdf',samplingRate:2000,channelLabels:['C3','CZ','C4']},
    }});
    expect(state.selectedEegProfileId).toBe('offline_replay');
    expect(state.replaySettings.filePath).toBe('D:/EEG/source.bdf');
    expect(state.replaySettings.channelLabels).toBe('C3,CZ,C4');
    expect(state.impedanceOpen).toBe(true);
  });
  it('preserves an operator draft when a delayed status arrives', () => {
    const state={...createInitialState(),selectedEegProfileId:'neuracle_w3_parrot32',deviceSelectionDirty:true,
      replaySettings:{sourceMode:'file',filePath:'draft.csv'}};
    applyPyProtocolMessage(state,{kind:'response',path:'/bci/device/status',payload:{
      deviceProfileId:'offline_replay',status:'disconnected',deviceConfig:{sourceMode:'demo'},
    }});
    expect(state.selectedEegProfileId).toBe('neuracle_w3_parrot32');
    expect(state.replaySettings.filePath).toBe('draft.csv');
  });
  it('does not overwrite unapplied file settings during replay status polling', () => {
    const state={...createInitialState(),selectedEegProfileId:'offline_replay',deviceConfigHydrated:true,
      replaySettings:{sourceMode:'file',filePath:'new.csv'}};
    applyPyProtocolMessage(state,{kind:'response',path:'/bci/replay/status',payload:{
      deviceProfileId:'offline_replay',status:'disconnected',deviceConfig:{sourceMode:'demo'},
    }});
    expect(state.replaySettings.filePath).toBe('new.csv');
  });
});


describe('contact presets follow confirmed device values', () => {
  it('shows one selected preset and clears it after a custom edit', () => {
    const preset=replayDeviceMixin.computed.replayContactPreset;
    expect(preset.call({replayState:{contactValues:{C3:50,C4:50}}})).toBe('good');
    expect(preset.call({replayState:{contactValues:{C3:120,C4:120}}})).toBe('yellow');
    expect(preset.call({replayState:{contactValues:{C3:200,C4:50}}})).toBe('bad');
    expect(preset.call({replayState:{contactValues:{C3:70,C4:50}}})).toBe('custom');
  });
});
