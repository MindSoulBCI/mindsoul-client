import { describe, it, expect, vi } from 'vitest';
import { ssvepCalibrationMixin } from './ssvep-calibration.js';
function app() {
  const s=ssvepCalibrationMixin.data();
  for(const [name,f] of Object.entries(ssvepCalibrationMixin.methods))s[name]=f.bind(s);
  s.beginCollection=vi.fn(async()=>({}));s.collectionEvent=vi.fn(async()=>true);s.finishCollection=vi.fn(async()=>({}));s.hasBridge=true;s.formatError=e=>e.message;s.pyStreaming=true;
  return s;
}
describe('SSVEP calibration controls',()=>{
  it('restores with explicit device-matched stimulus configuration',async()=>{
    const s=app();s.ssvepSelectedArchive='saved';s.parseFreqs=()=>[12,15];s.ssvepWindowTime=1;s.ssvepChannels='O1,OZ,O2';
    s.ssvepArchiveCall=vi.fn(async()=>({adaptationTrials:2,counts:{A:1,B:1}}));
    await s.restoreSsvepCalibration();
    expect(s.ssvepArchiveCall).toHaveBeenCalledWith('restore',expect.objectContaining({sessionId:'saved',refreshRate:60,channels:['O1','OZ','O2']}));
    expect(s.ssvepArchiveBusy).toBe(false);
  });
  it('closing the stimulus cancels an in-flight labelled update without stopping EEG',()=>{
    const s=app();s.ssvepStimulusOpen=true;s.ssvepBusy=true;s.ssvepArchiveCall=vi.fn(()=>Promise.resolve());
    vi.stubGlobal('cancelAnimationFrame',vi.fn());s.closeSsvepStimulus();
    expect(s.ssvepStimulusOpen).toBe(false);expect(s.ssvepArchiveCall).toHaveBeenCalledWith('cancel');
    expect(s.pyStreaming).toBe(true);vi.unstubAllGlobals();
  });
  it('will not start a trial before measured refresh rate is available',async()=>{
    const s=app();s.classifySsvep=vi.fn();await s.runSsvepStimulusTrial();expect(s.classifySsvep).not.toHaveBeenCalled();
  });
});

describe('continuous SSVEP inference',()=>{
  function ready(){const a=app();a.ssvepStimulusOpen=true;a.ssvepMeasuredFps=60;a.ssvepEngine='project1_online_tdca';a.ssvepCalibrationLabel='';return a;}
  it('never starts a labelled calibration loop',async()=>{
    const a=ready();a.ssvepCalibrationLabel='A';a.classifySsvep=vi.fn();await a.startSsvepContinuous();expect(a.classifySsvep).not.toHaveBeenCalled();
  });
  it('awaits each completed window and stops on failure',async()=>{
    vi.stubGlobal('document',{hidden:false});const a=ready();let running=0,max=0,calls=0;
    a.classifySsvep=async()=>{running++;max=Math.max(max,running);await Promise.resolve();a.ssvepPrediction=++calls<3?{label:'B'}:null;running--;return {kind:'response'};};
    await a.startSsvepContinuous();expect(calls).toBe(3);expect(max).toBe(1);expect(a.ssvepContinuous).toBe(false);vi.unstubAllGlobals();
  });
  it('stops before acquiring when hidden or timing is invalid',async()=>{
    vi.stubGlobal('document',{hidden:true});const a=ready();a.classifySsvep=vi.fn();await a.startSsvepContinuous();expect(a.classifySsvep).not.toHaveBeenCalled();expect(a.ssvepContinuous).toBe(false);vi.unstubAllGlobals();
  });
  it('cancels acquisition and clears the visible result on stop',()=>{
    const a=ready();a.ssvepBusy=true;a.ssvepPrediction={label:'A'};a.ssvepArchiveCall=vi.fn(()=>Promise.resolve());a.stopSsvepContinuous();expect(a.ssvepPrediction).toBe(null);expect(a.ssvepArchiveCall).toHaveBeenCalledWith('cancel');
  });
});


describe('SSVEP display geometry and refresh',()=>{
  it('calculates smaller separated targets from physical dimensions',()=>{
    const a=app();const g=a.ssvepLayoutPixels(1920,1920,1080);
    expect(g.size).toBeGreaterThan(140);expect(g.size).toBeLessThan(160);
    expect(g.separation).toBeGreaterThan(750);
    expect(g.separation-g.size).toBeGreaterThan(g.size*3);
  });
  it('refuses a clipped layout rather than moving targets closer',()=>{
    const a=app();expect(()=>a.ssvepLayoutPixels(500,1920,700)).toThrow('窗口');
  });
  it('detects a 165Hz screen instead of assuming 60Hz',()=>{
    const a=app();expect(a.ssvepMeasuredRefresh(164.9)).toBe(165);expect(a.ssvepMeasuredRefresh(59.9)).toBe(60);
  });
});


it('keeps the last completed prediction visible while the next window is collected', async()=>{
  const a=app();vi.stubGlobal('document',{hidden:false});a.ssvepStimulusOpen=true;a.ssvepMeasuredFps=60;a.ssvepEngine='project1_online_tdca';a.ssvepCalibrationLabel='';a.ssvepPrediction={label:'A'};
  let finish; a.classifySsvep=vi.fn(()=>new Promise(resolve=>{finish=resolve;}));
  const loop=a.startSsvepContinuous();expect(a.ssvepPrediction.label).toBe('A');
  expect(a.classifySsvep).toHaveBeenCalledWith({keepResult:true});
  a.stopSsvepContinuous();finish({kind:'response'});await loop;expect(a.ssvepPrediction).toBe(null);vi.unstubAllGlobals();
});

it('shows supervised calibration target rather than treating the predicted class as a label',()=>{
  const a=app();a.ssvepPrediction={label:'A',updated:true,calibrationTarget:'B'};
  expect(ssvepCalibrationMixin.computed.ssvepStatusMessage.call(a)).toBe('已按 B 保存');
});

it('excludes an operator-rejected calibration trial and refreshes class counts',async()=>{
  const a=app();a.ssvepLastSavedArchive='ssvep-abc';a.parseFreqs=()=>[12,15];a.ssvepWindowTime=3;a.ssvepChannels='O1,OZ,O2';
  a.ssvepArchiveCall=vi.fn(async()=>({counts:{A:2,B:1}}));a.listSsvepCalibrations=vi.fn();
  await a.ssvepUndoLast();
  expect(a.ssvepArchiveCall).toHaveBeenCalledWith('undo',expect.objectContaining({sessionId:'ssvep-abc',refreshRate:60}));
  expect(a.ssvepCalibrationCounts).toEqual({A:2,B:1});expect(a.ssvepLastSavedArchive).toBe('');
});

it('excludes the selected historical trial rather than always removing the last one',async()=>{
 const a=app();a.ssvepLastSavedArchive='ssvep-abc';a.parseFreqs=()=>[12,15];a.ssvepWindowTime=3;a.ssvepChannels='O1,OZ,O2';
 a.ssvepArchiveCall=vi.fn(async()=>({counts:{A:2,B:1}}));a.ssvepLoadHistory=vi.fn();a.listSsvepCalibrations=vi.fn();
 await a.ssvepExcludeTrial('trial-earlier.npz');
 expect(a.ssvepArchiveCall).toHaveBeenCalledWith('exclude',expect.objectContaining({excludeTrialId:'trial-earlier.npz'}));
 expect(a.ssvepCalibrationCounts).toEqual({A:2,B:1});expect(a.ssvepLoadHistory).toHaveBeenCalled();
});

it('refreshes real model counts instead of carrying a stale calibration badge into online recognition',async()=>{
 const a=app();a.ssvepCalibrationCounts={A:14,B:14};a.ssvepArchiveCall=vi.fn(async()=>({hasModel:false,counts:{A:0,B:0},sessionId:null}));
 await a.ssvepRefreshModelState();expect(a.ssvepCalibrationCounts).toEqual({A:0,B:0});expect(a.ssvepLastSavedArchive).toBe('');
});
