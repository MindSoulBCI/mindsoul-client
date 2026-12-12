const TASK_NAMES={'emotion-video':'情绪视频采集','cognitive-nback':'认知N-back采集','intent-gallery':'意图匹配',attention:'专注力',ssvep:'SSVEP打字','image-rsvp':'图像识别','chinese-text':'文字识别','legacy-reading':'文字识别','robot-fingers':'十指运动范式','robot-directions':'四方向运动范式','mi-formal':'运动想象','mi-practice':'运动想象练习','mi-online':'运动想象在线识别',emotion:'情绪识别','model-emotion':'情绪识别','model-eeg-text':'文字识别','model-eeg-image':'图像识别','model-humanoid':'人形机器人','model-exoskeleton':'空间移动',manual:'手动录制'};
export function recordingDefaults(task,metadata={},host={}){
 const subject=String(metadata.subject_id||metadata.subject||(task.startsWith('mi-')?host.miConfig?.subject:host.taskSubject)||'P001').trim()||'P001';
 const taskName=metadata.taskName||(task==='ssvep'&&metadata.calibrationTarget?'SSVEP校准':TASK_NAMES[task])||task;
 return {subjectId:subject,taskName,recordingName:subject+'_'+taskName};
}
export function validRecordingName(name){return name.length<=80&&!/[<>:"/\\|?*\x00-\x1f]/.test(name)&&!/[. ]$/.test(name)&&!(/^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$/i.test(name));}
export const recordingNamingMixin={
 data(){return {recordingNameDialog:false,recordingNameInput:'',recordingNameSubject:'P001',recordingNameSubjectLocked:false,recordingNameTask:'',recordingNameError:'',recordingNameResolve:null};},
 methods:{
  requestRecordingName(task,metadata={}){
   if(this.recordingNameResolve)return Promise.reject(Error('请先完成当前采集命名'));
   const defaults=recordingDefaults(task,metadata,this);
   this.recordingNameInput='';this.recordingNameSubjectLocked=!!(metadata.subject_id||metadata.subject);this.recordingNameSubject=defaults.subjectId;this.recordingNameTask=defaults.taskName;this.recordingNameError='';this.recordingNameDialog=true;
   return new Promise(resolve=>{this.recordingNameResolve=resolve;this.$nextTick(()=>this.$refs.recordingNameField?.focus());});
  },
  finishRecordingName(accepted){
   if(!this.recordingNameResolve)return;
   const subject=this.recordingNameSubject.trim();
   const name=this.recordingNameInput.trim()||(subject+'_'+this.recordingNameTask);
   if(accepted&&(!subject||!validRecordingName(name))){this.recordingNameError='请填写被试编号；名称最多80字，不能包含 \\ / : * ? " < > | 或保留文件名';return;}
   const resolve=this.recordingNameResolve;this.recordingNameResolve=null;this.recordingNameDialog=false;
   resolve(accepted?{recordingName:name,subjectId:subject,taskName:this.recordingNameTask}:null);
  },
 },
 beforeUnmount(){this.finishRecordingName(false);},
};
