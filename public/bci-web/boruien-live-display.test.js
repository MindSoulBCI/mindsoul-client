import {beforeAll,afterAll,it,expect,vi} from 'vitest';
import {createWaveformBuffer} from './waveform.js';
import {decodeDisplayFrame} from './raw-display.js';
import {LIVE_SOURCE_MISMATCH_MESSAGE} from './live-source.js';

let app;
beforeAll(async()=>{
  vi.stubGlobal('Vue',{createApp(value){app=value;return{mount(){}};},markRaw:x=>x,nextTick:cb=>cb?.()});
  vi.stubGlobal('requestAnimationFrame',()=>0);
  await import('./app.js');
});
afterAll(()=>vi.unstubAllGlobals());
function state(){
  return {selectedEegProfileId:'boruien_eeg32pro',pyDataSource:'',eegDataMode:'live',hasBridge:true,isReplayDevice:false,
    rawMonitorSeen:false,liveWaveformBuffer:createWaveformBuffer(4000),waveformRevision:0,liveDisplayFilterApplied:null,liveDisplayNotchApplied:null,
    eegLastSeq:null,eegLastFrameAt:0,eegFrameIntervals:[],eegPacketLoss:0,initialRangePending:false,waveRenderPending:false,lastWaveRenderAt:0,
    workflowError:LIVE_SOURCE_MISMATCH_MESSAGE,renderWave:vi.fn(),rejectLiveSource:vi.fn()};
}
function frame(source='boruien108:big:big:signed:5.0:24'){
  const rows=32,cols=250,bytes=new Uint8Array(rows*cols*8),view=new DataView(bytes.buffer);
  for(let r=0;r<rows;r++)for(let c=0;c<cols;c++)view.setFloat64((r*cols+c)*8,10*Math.sin(c/7)+r,true);
  return {seq:0,channelCount:rows,sampleCount:cols,encoding:'float64-le-base64',dataB64:Buffer.from(bytes).toString('base64'),dataSource:source,
    samplingRate:2000,sourceSamplingRate:2000,sourceEndSample:250,channelLabels:Array.from({length:rows},(_,i)=>'CH'+(i+1))};
}
it('passes a real backend-format native frame into the waveform buffer and labels it live',()=>{
  const s=state();app.methods.acceptLiveFrame.call(s,decodeDisplayFrame(frame()),true);
  expect(s.rejectLiveSource).not.toHaveBeenCalled();expect(s.liveWaveformBuffer.channels).toHaveLength(32);
  expect(s.liveWaveformBuffer.channels[0]).toHaveLength(250);expect(s.liveWaveformBuffer.channels[0][3]).toBeCloseTo(10*Math.sin(3/7));
  expect(s.workflowError).toBe('');expect(s.pySamplingRate).toBe(2000);expect(s.waveformMeta).toBe('实时');
  expect(app.computed.eegSourceLabel.call(s)).toBe('实时');
});
it('keeps unrelated workflow errors and still rejects sync-box, replay and cross-vendor frames',()=>{
  const s=state();s.workflowError='另一项任务失败';app.methods.acceptLiveFrame.call(s,decodeDisplayFrame(frame()),true);
  expect(s.workflowError).toBe('另一项任务失败');
  for(const source of ['boruien_syncbox','simulator','virtual_replay_demo','huiren_eegpro32']){
    const bad=state();app.methods.acceptLiveFrame.call(bad,decodeDisplayFrame(frame(source)),true);
    expect(bad.rejectLiveSource).toHaveBeenCalledOnce();expect(bad.liveWaveformBuffer.channels).toHaveLength(0);
  }
});
