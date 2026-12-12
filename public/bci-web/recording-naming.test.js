import {describe,it,expect,vi} from 'vitest';
import {recordingDefaults,recordingNamingMixin,validRecordingName} from './recording-naming.js';
import {collectionLifecycleMixin} from './collection-lifecycle.js';
function ctx(){const s={...recordingNamingMixin.data(),$nextTick:fn=>fn(),$refs:{}};for(const [k,v] of Object.entries(recordingNamingMixin.methods))s[k]=v.bind(s);return s;}
describe('recording name before acquisition',()=>{
 it.each([['chinese-text','文字识别'],['image-rsvp','图像识别'],['ssvep','SSVEP打字'],['attention','专注力'],['robot-fingers','十指运动范式'],['robot-directions','四方向运动范式'],['mi-formal','运动想象']])('defaults %s to subject plus task', (task,label)=>{expect(recordingDefaults(task,{subject_id:'S01'}).recordingName).toBe('S01_'+label)});
 it('empty input confirms default; unicode custom name is preserved',async()=>{
  const s=ctx();let pending=s.requestRecordingName('attention',{subject_id:'被试1'});
  expect(s.recordingNameDialog).toBe(true);s.finishRecordingName(true);
  expect(await pending).toMatchObject({recordingName:'被试1_专注力',subjectId:'被试1'});
  pending=s.requestRecordingName('attention');s.recordingNameInput='第二天_闭眼对照';s.finishRecordingName(true);
  expect((await pending).recordingName).toBe('第二天_闭眼对照');
 });
 it('cancel does not start EEG or stimuli',async()=>{
  const s={...collectionLifecycleMixin.data(),hasBridge:true,pyStreaming:true,eegLastFrameAt:performance.now(),requestRecordingName:vi.fn(async()=>null),collectionCall:vi.fn()};
  await expect(collectionLifecycleMixin.methods.beginCollection.call(s,'ssvep')).rejects.toThrow('已取消采集');
  expect(s.collectionCall).not.toHaveBeenCalled();expect(s.collectionStarting).toBe(false);
 });
 it('invalid path and Windows reserved names cannot be confirmed',async()=>{
  expect(validRecordingName('../S01')).toBe(false);expect(validRecordingName('CON')).toBe(false);
  const s=ctx();const pending=s.requestRecordingName('attention');s.recordingNameInput='bad/name';s.finishRecordingName(true);
  expect(s.recordingNameDialog).toBe(true);expect(s.recordingNameError).not.toBe('');s.finishRecordingName(false);expect(await pending).toBeNull();
 });
});
