import { afterEach, describe, expect, it, vi } from 'vitest';
import { miWorkbenchMixin } from './mi-workbench.js';

function app() {
  const state = miWorkbenchMixin.data();
  for (const [k, f] of Object.entries(miWorkbenchMixin.methods)) state[k] = f.bind(state);
  state.hasBridge = true; state.liveElapsedSeconds = 0;
  state.formatError = e => e.message || String(e);
  return state;
}
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe('MI operator/participant synchronization', () => {
  it('presents sustained task then rest in order and stops when the actual plan ends', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('document', { hidden: false });
    vi.stubGlobal('Vue', { nextTick: () => Promise.resolve() });
    vi.stubGlobal('requestAnimationFrame', cb => setTimeout(cb, 16));
    const a = app();
    const calls = [];
    let nextCount = 0;
    const session = {config:{durations:{imagery:2,rest:.5}}};
    a.miWB = { active: true, paused: false, session };
    a.miCall = async (action,p) => {
      calls.push([action,p]);
      if (action === 'next' && ++nextCount === 2) return { active: false, paused: false, session };
      return { active: true, paused: false, current: {label:'left',block:0}, session };
    };
    const run = a.miRun();
    await vi.advanceTimersByTimeAsync(6000);
    await run;
    expect(calls.filter(c=>c[0]==='phase').map(c=>c[1].phase)).toEqual(['imagery','rest']);
    expect(a.miWB.active).toBe(false);
    expect(a.miTimeline).toHaveLength(2);
  });
  it('pauses a hidden participant display rather than continuing false task labels', async () => {
    vi.stubGlobal('document', { hidden: true });
    const a=app();
    a.miWB={active:true,paused:false};
    const calls=[];
    a.miCall=async action=>{calls.push(action);return {active:true,paused:action==='pause',current:{label:'right'}};};
    await a.miRun();
    expect(calls).toEqual(['pause']);
    expect(a.miWB.paused).toBe(true);
  });
  it('allows emergency pause while another operator action is busy', async () => {
    const a=app();a.miBusy=true;a.miWB={active:true,paused:false};
    a.miCall=vi.fn(async()=>({active:true,paused:true}));
    await a.miPause('Esc');
    expect(a.miCall).toHaveBeenCalledWith('pause',{reason:'Esc'});
    expect(a.miWB.paused).toBe(true);
  });
  it('prediction requests contain no prompted or actual target labels', async () => {
    const a=app();a.miDisplayLabel='left';a.miMinScore=.7;
    a.miCall=vi.fn(async()=>({label:'right',scores:[.1,.8,.1],classes:['left','right','rest'],sampleEnd:200}));
    await a.miPredict();
    expect(a.miCall).toHaveBeenCalledWith('predict',{minScore:.7});
    expect(a.miPrediction.label).toBe('right');
  });
});

describe('MI live results and simple participant cues', () => {
  it('keeps the instructed class during imagery without extra instruction text', () => {
    const a=app(); a.miWB={active:true,paused:false}; a.miDisplayPhase='imagery';a.miDisplayLabel='left';
    for(const k of ['miParticipantLabel','miParticipantTaskVisible']) Object.defineProperty(a,k,{get:()=>miWorkbenchMixin.computed[k].call(a)});
    expect(miWorkbenchMixin.computed.miParticipantTitle.call(a)).toBe('左手');
    a.miDisplayPhase='rest';expect(miWorkbenchMixin.computed.miParticipantTitle.call(a)).toBe('休息');
    a.miWB.paused=true;expect(miWorkbenchMixin.computed.miParticipantTitle.call(a)).toBe('已暂停');
  });
  it('ignores an in-flight result after the operator stops', async () => {
    const a=app();let resolve; a.miCall=()=>new Promise(r=>{resolve=r;});
    const request=a.miPredict();a.miStopOnline();resolve({label:'left',scores:[1,0,0,0]});await request;
    expect(a.miPrediction).toBe(null);expect(a.miOnlineHistory).toHaveLength(0);
  });
  it('does not start online inference without fresh acquisition', () => {
    const a=app();a.miModelPassed=true;a.pyStreaming=false;a.miWB={active:false,eegFresh:false};
    a.miStartOnline();expect(a.miOnline).toBe(false);expect(a.miError).toContain('实时脑电');
  });
});


it('only offers the three requested classes and computes a 180-trial default plan',()=>{
  const a=app();expect(miWorkbenchMixin.computed.miClasses.call(a)).toEqual(['left','right','rest']);
  expect(miWorkbenchMixin.computed.miPlanCount.call(a)).toBe(180);
});

it('defaults to MI channels and centers the independently scaled review waveform',()=>{
 const a=app();a.liveWaveformBuffer={labels:['FP1','C3','CZ','C4','O1']};
 expect(a.miMonitorAll).toBe(false);
 expect(miWorkbenchMixin.computed.miMonitorIndices.call(a)).toEqual([1,2,3]);
 expect(a.miReviewUv).toBe(25);expect(a.miReviewFilter).toBe('0.5-40');
});

it('does not attach a late preview response to a different selected trial',async()=>{
 const a=app();let resolveOld,resolveNew;
 a.miCall=(_action,p)=>new Promise(resolve=>{if(p.trialId==='old')resolveOld=resolve;else resolveNew=resolve;});
 vi.stubGlobal('Vue',{nextTick:()=>Promise.resolve()});a.miRenderReview=vi.fn();
 const old=a.miInspect({id:'old',file:'old.npz'});const current=a.miInspect({id:'new',file:'new.npz'});
 resolveNew({data:[[0,1]],channelLabels:['C3'],samplingRate:250});await current;
 resolveOld({data:[[99,99]],channelLabels:['C4'],samplingRate:250});await old;
 expect(a.miReviewTrial.id).toBe('new');expect(a.miReviewBuffer.labels).toEqual(['C3']);expect(a.miReviewBuffer.channels).toEqual([[0,1]]);
});
