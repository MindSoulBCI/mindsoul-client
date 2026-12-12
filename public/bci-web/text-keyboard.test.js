import {test} from 'vitest';
import assert from 'node:assert/strict';
import {textKeyboardMixin} from './text-keyboard.js';
function app(){
  const a={...textKeyboardMixin.data(),pyStreaming:true,hasBridge:true,isRecording:true,eegLastFrameAt:performance.now(),ssvepStimulusOpen:false,ssvepBusy:false,ssvepContinuous:false};
  for(const [k,v] of Object.entries(textKeyboardMixin.methods)) a[k]=v.bind(a);
  for(const [k,v] of Object.entries(textKeyboardMixin.computed))Object.defineProperty(a,k,{get:()=>v.call(a)});
  a.collectionEvent=async()=>true;a.beginCollection=async()=>{};a.finishCollection=async()=>{};a.ssvepOpenOnline=()=>{a.ssvepStimulusOpen=true};return a;
}
test('text start permits automatic recording but requires a fresh stream',()=>{const a=app();a.isRecording=false;assert.equal(a.textTaskCanStart,true);a.eegLastFrameAt=performance.now()-4000;assert.equal(a.textTaskCanStart,false);});
test('keyboard does not add character before valid accepted EEG A',()=>{const a=app();a.typingSelect('G');assert.equal(a.typingText,'');a.typingApplyPrediction();assert.equal(a.typingText,'');});
test('keyboard accepts only accepted A, rejects B and NO_DECISION',()=>{const a=app();for(const [p,expected] of [[{accepted:false,label:'A'},''],[{accepted:true,label:'B'},''],[{accepted:true,label:'NO_DECISION'},''],[{accepted:true,label:'A'},'G']]){a.typingSelect('G');a.typingPendingAt=Date.now()-100;a.typingSnapshot=p;a.typingSnapshotAt=Date.now();a.typingApplyPrediction();assert.equal(a.typingText,expected);}});
test('keyboard rejects a stale decision',()=>{const a=app();a.typingSelect('X');a.typingPendingAt=Date.now()-65000;a.typingSnapshotAt=Date.now()-62000;a.typingSnapshot={accepted:true,label:'A'};assert.equal(a.typingCanApply,false);a.typingApplyPrediction();assert.equal(a.typingText,'');});
test('keyboard opens established SSVEP overlay only with live frame',()=>{const a=app();a.typingSelect('A');a.typingOpenStimulus();assert.equal(a.ssvepStimulusOpen,true);assert.ok(a.typingPendingAt>0);});
test('READ markers send sentence and subject information and require write acknowledgment',async()=>{const a=app();a.textTaskSubject='S01';let payload;a.requestProtocol=async (_target,_path,body)=>{payload=body;return {kind:'response',payload:{recordingWritten:true}};};assert.equal(await a.textTaskMarker('READ_START',Date.now(),'t-1'),true);assert.equal(payload.paradigm,'eeg-text');assert.equal(payload.text,a.textTaskSentences[0]);assert.equal(payload.meta.subject,'S01');});
