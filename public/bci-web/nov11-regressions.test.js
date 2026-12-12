import {describe,it,expect,vi,afterEach} from 'vitest';
import {miWorkbenchMixin,NINE,ATC22} from './mi-workbench.js';
import {gazeKeyboardMixin} from './gaze-keyboard.js';import {textKeyboardMixin} from './text-keyboard.js';import {ssvepCalibrationMixin} from './ssvep-calibration.js';import {taskIntegrationMixin} from './task-catalog.js';
afterEach(()=>vi.unstubAllGlobals());
it('MI defaults to nine displayed channels in requested order even with extra electrodes',()=>{const labels=['FC5','F4','F3','CZ','P4','FZ','C3','C4','P3','PZ','OZ'];const ctx={waveformRevision:0,liveWaveformBuffer:{labels},miMonitorAll:false};expect(miWorkbenchMixin.computed.miMonitorIndices.call(ctx).map(i=>labels[i])).toEqual(NINE.split(','));ctx.miMonitorAll=true;expect(miWorkbenchMixin.computed.miMonitorIndices.call(ctx)).toHaveLength(labels.length);});
it('uses four classes for nine-channel and three without rest for ATCNet',()=>{const f=miWorkbenchMixin.computed.miClasses;expect(f.call({miWB:{active:false},miConfig:{engine:'nine'}})).toEqual(['left','right','feet','rest']);expect(f.call({miWB:{active:false},miConfig:{engine:'atcnet'}})).toEqual(['left','right','feet']);expect(ATC22.split(',')).toHaveLength(22);});
it('SSVEP defaults to frequency matching and uses standard QWERTY rows',()=>{expect(ssvepCalibrationMixin.data().ssvepDecoder).toBe('fbcca');const rows=textKeyboardMixin.computed.typingKeyRows();expect(rows.slice(0,3).map(r=>r.join(''))).toEqual(['QWERTYUIOP','ASDFGHJKL','ZXCVBNM']);expect(rows.flat().filter(k=>k.length===1)).toHaveLength(26);});
it('advances gaze calibration from valid camera features without a mouse event',()=>{
 let now=2100;vi.stubGlobal('performance',{now:()=>now});const methods=gazeKeyboardMixin.methods;const ctx={gazeTarget:{x:120,y:70},gazeHoverAt:0,gazeRecent:[],gazePhase:'calibrate',gazeStep:0,gazeRows:[],gazeModel:null,gazeLayoutSignature:'fixed',gazeSignature:()=> 'fixed',gazeNextTarget:vi.fn(),gazeLayoutChanged:vi.fn()};ctx.gazeCaptureTarget=()=>methods.gazeCaptureTarget.call(ctx);
 for(const t of [750,1000,1250,1500,1750,2100])methods.gazeAcceptFeatures.call(ctx,[1,.1,.2],t);
 expect(ctx.gazeStep).toBe(1);expect(ctx.gazeRows.length).toBeGreaterThanOrEqual(4);expect(ctx.gazeNextTarget).toHaveBeenCalledOnce();expect(ctx.gazeLayoutChanged).not.toHaveBeenCalled();
});
it('does not advance gaze calibration without visible valid eyes',()=>{const capture=vi.fn();const ctx={gazeTarget:{x:1,y:1},gazeHoverAt:0,gazeRecent:[],gazeCaptureTarget:capture};gazeKeyboardMixin.methods.gazeAcceptFeatures.call(ctx,null,2500);expect(capture).not.toHaveBeenCalled();expect(ctx.gazeHoverAt).toBe(2500);});
it('allows incidental scrolling when fixed keyboard geometry is unchanged',()=>{vi.stubGlobal('document',{querySelector:()=>({classList:{contains:()=>true}})});const ctx={gazeRunning:true,gazeApproved:true,gazeStop:vi.fn()};gazeKeyboardMixin.methods.gazeLayoutChanged.call(ctx,{type:'scroll'});expect(ctx.gazeStop).not.toHaveBeenCalled();expect(ctx.gazeApproved).toBe(true);});
it('does not reject otherwise valid baseline solely for a large amplitude',async()=>{const ctx={taskBaselineBusy:false,taskBusy:false,pyStreaming:true,taskIsRobot:false,pyDataSource:'huiren',taskRequest:vi.fn().mockResolvedValue({samplingRate:1000,channels:[{channel:'C3',std:30,peakToPeak:600}]}),formatError:e=>e.message};await taskIntegrationMixin.methods.taskCheckBaseline.call(ctx);expect(ctx.taskBaselineAt).toBeGreaterThan(0);expect(ctx.taskSignalWarning).toContain('幅度');});
it('names failed electrodes rather than a generic baseline error',async()=>{const ctx={taskBaselineBusy:false,taskBusy:false,pyStreaming:true,taskIsRobot:false,taskRequest:vi.fn().mockResolvedValue({channels:[{channel:'F3',std:0,peakToPeak:0}]}),formatError:e=>e.message};await taskIntegrationMixin.methods.taskCheckBaseline.call(ctx);expect(ctx.taskError).toContain('F3');expect(ctx.taskBaselineAt).toBe(0);});
it('blocks a 32-channel live signal from being presented as the 63-channel image model input',()=>{expect(taskIntegrationMixin.computed.taskInputMismatch.call({liveWaveformBuffer:{labels:Array(32).fill('X')},remoteTaskType:'EEG_IMAGE'})).toContain('63');});
function practiceContext(){
 const phases=[];const ctx={miWB:{active:false},miClasses:['left','right','feet'],miPracticeGeneration:0,miConfig:{engine:'atcnet',durations:{imagery:4,rest:2}},beginCollection:vi.fn(async()=>({})),collectionEvent:vi.fn(async()=>true),finishCollection:vi.fn(async()=>({})),$nextTick:()=>Promise.resolve()};
 Object.defineProperty(ctx,'miDisplayPhase',{set:value=>phases.push(value)});return {ctx,phases};
}
it('ATCNet practice follows four-second cue, four-second imagery and two-second rest',async()=>{
 let now=0;vi.stubGlobal('performance',{now:()=>now});vi.stubGlobal('requestAnimationFrame',cb=>{now+=1000;cb();return 1;});
 const {ctx,phases}=practiceContext();await miWorkbenchMixin.methods.miStartPractice.call(ctx,'left');
 expect(phases).toEqual(['cue','imagery','rest','idle']);expect(now).toBe(10000);expect(ctx.miPractice).toBe(false);
 expect(ctx.beginCollection).toHaveBeenCalledWith('mi-practice',{label:'left',mode:'practice',engine:'atcnet'});
 expect(ctx.collectionEvent.mock.calls.map(([,meta])=>[meta.phase,meta.duration_s])).toEqual([['cue',4],['imagery',4],['rest',2]]);
 expect(ctx.finishCollection).toHaveBeenCalledWith('mi-practice','completed');
});
it('does not present practice stimuli if automatic recording cannot start',async()=>{
 const {ctx,phases}=practiceContext();ctx.beginCollection.mockRejectedValue(new Error('录制启动失败'));
 await miWorkbenchMixin.methods.miStartPractice.call(ctx,'left');expect(phases).toEqual([]);expect(ctx.miError).toBe('录制启动失败');expect(ctx.collectionEvent).not.toHaveBeenCalled();
});
it('stops practice and saves the error state when a stimulus marker fails',async()=>{
 const {ctx,phases}=practiceContext();ctx.collectionEvent.mockRejectedValue(new Error('标记写入失败'));
 await miWorkbenchMixin.methods.miStartPractice.call(ctx,'left');expect(phases).toEqual(['cue','idle']);expect(ctx.miPractice).toBe(false);expect(ctx.miError).toBe('标记写入失败');expect(ctx.finishCollection).toHaveBeenCalledWith('mi-practice','marker_error');
});

import {predictionLabel,predictionScores} from './task-results.js';
it('displays the FACED prediction and real probability dictionary',()=>{const r={result:{predicted_emotion:'neutral',probabilities:{neutral:.7,joy:.3}}};expect(predictionLabel(r)).toBe('neutral');expect(predictionScores(r)).toEqual([{label:'neutral',value:.7},{label:'joy',value:.3}]);});
it('preserves text reconstruction and named array scores from model envelopes',()=>{const r={data:{predicted_text:'actual text',class_names:['left','right'],scores:[.4,.6]}};expect(predictionLabel(r)).toBe('actual text');expect(predictionScores(r)[1]).toEqual({label:'right',value:.6});});
