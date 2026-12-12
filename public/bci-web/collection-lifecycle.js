import {recordingNamingMixin} from './recording-naming.js';
import {withDeadline} from './async-control.js';
export const collectionLifecycleMixin={
 mixins:[recordingNamingMixin],
 data(){return {collectionActive:null,collectionSessions:[],collectionBusy:false,collectionMessage:'',collectionError:'',collectionPending:0,collectionFailure:0,collectionMarkerQueue:Promise.resolve(),collectionFinishPromise:null,collectionStarting:false,collectionBeginRequest:null};},
 mounted(){if(this.hasBridge)this.collectionList();},
 methods:{
  async collectionCall(action,payload={}){const r=await withDeadline(()=>this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py','/bci/collection/'+action,payload)}),action==='export'?180000:15000);if(r?.kind==='error')throw Error(r.payload?.message||'采集会话操作失败');return r.payload;},
  async beginCollection(task,metadata={},schedule=[]){
   if(this.collectionFinishPromise)await this.collectionFinishPromise;
   if(this.collectionActive){if(this.collectionActive.task===task)return this.collectionActive;throw Error('请先结束当前采集任务并保存');}
   if(this.collectionStarting)throw Error('正在准备录制，请稍候');
   if(!this.hasBridge||!this.pyStreaming||this.diagnosticPreview||!this.eegLastFrameAt||performance.now()-this.eegLastFrameAt>3000)throw Error('请先连接 EEG 并确认正在接收有效数据');
   this.collectionStarting=true;this.collectionError='';
   try{const naming=await this.requestRecordingName(task,metadata);if(!naming)throw Error('已取消采集');
    if(!metadata.subject_id&&!metadata.subject)this.taskSubject=naming.subjectId;
    if(!this.pyStreaming||!this.eegLastFrameAt||performance.now()-this.eegLastFrameAt>3000)throw Error('脑电数据已中断，请重新开始');
    metadata={...metadata,subject_id:naming.subjectId,taskName:naming.taskName,recordingName:naming.recordingName};
    if(!this.collectionBeginRequest||this.collectionBeginRequest.task!==task)this.collectionBeginRequest={task,id:crypto.randomUUID()};const r=await this.collectionCall('start',{task,recordingName:naming.recordingName,requestId:this.collectionBeginRequest.id,metadata:{...metadata,device:this.selectedEegProfileId,channelLabels:this.liveWaveformBuffer?.labels,samplingRate:this.liveWaveformBuffer?.samplingRate,source:this.pyDataSource,clientVersion:'2.0.0',markerTransport:'client_protocol_to_bdf_jsonl',stimulationTTL:false,lslEnabled:false},schedule});this.collectionActive=r;this.collectionBeginRequest=null;this.collectionFailure=0;this.collectionApplyRecording(r.recordingStatus);this.collectionMessage='原始 EEG 录制中';return r;}
   catch(e){this.collectionError=e.message;throw e;}finally{this.collectionStarting=false;}
  },
  collectionApplyRecording(s){if(!s)return;this.isRecording=!!s.manualRecording;this.recordingUnknown=false;this.recordingFilePath=s.manualFilePath||this.recordingFilePath;this.recordingStartTime=s.manualStartedAt||this.recordingStartTime;},
  collectionEvent(type,meta={},at=Date.now()){
   const session=this.collectionActive;if(!session)return Promise.resolve(false);
   const payload={markerId:crypto.randomUUID(),markerType:type,markerAt:Math.round(at),trigger:'client',paradigm:session.task,trialId:meta.trial_id??meta.trial??'',phase:meta.phase||type,meta:{collectionSessionId:session.id,...meta}};
   this.collectionPending++;
   const request=this.collectionMarkerQueue.then(async()=>{const r=await withDeadline(()=>this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py','/xr/marker/report',payload)}),2500);if(r?.kind==='error'||r?.payload?.recordingWritten!==true)throw Error('刺激事件未确认写入脑电录制');return true;});
   this.collectionMarkerQueue=request.catch(e=>{this.collectionFailure++;this.collectionError=e.message;return false;}).finally(()=>{this.collectionPending--;});
   return request;
  },
  async recordModelWindow(task,seconds){await this.beginCollection(task,{windowSeconds:seconds,labels:'model_predictions_not_ground_truth'});await this.collectionEvent('MODEL_WINDOW_START',{windowSeconds:seconds});const end=performance.now()+seconds*1000;while(performance.now()<end){if(this.collectionActive?.task!==task||!this.pyStreaming||!this.isRecording||!this.eegLastFrameAt||performance.now()-this.eegLastFrameAt>3000)throw Error('模型窗口采集已中断');await new Promise(resolve=>setTimeout(resolve,100));}await this.collectionEvent('MODEL_WINDOW_END',{windowSeconds:seconds});},
  finishCollection(task,status='completed',summary={},events=[]){
   if(this.collectionFinishPromise)return this.collectionFinishPromise;
   if(!this.collectionActive||this.collectionActive.task!==task)return Promise.resolve(null);
   this.collectionFinishPromise=this.collectionFinish(task,status,summary,events).finally(()=>{this.collectionFinishPromise=null;});return this.collectionFinishPromise;
  },
  async collectionFinish(task,status,summary,events){this.collectionBusy=true;try{
   await this.collectionMarkerQueue;
   try{await this.collectionEvent('COLLECTION_END',{status,summary});}catch{status='marker_error';}
   await this.collectionMarkerQueue;
   const r=await this.collectionCall('finish',{sessionId:this.collectionActive.id,status,summary:{...summary,markerFailures:this.collectionFailure},events});this.collectionActive=null;this.collectionApplyRecording(r.recordingStatus);this.collectionMessage=r.recordingStatus?.manualRecording?'任务已结束；手动录制仍在继续，请停止录制后导出':'任务已结束，原始脑电已保存';await this.collectionList();if(this.loadRecordingSegments)this.loadRecordingSegments();return r;
  }catch(e){this.collectionError=e.message;throw e;}finally{this.collectionBusy=false;}},
  async collectionList(){try{this.collectionSessions=(await this.collectionCall('list')).sessions;}catch(e){this.collectionError=e.message;}},
  async collectionExport(id){this.collectionBusy=true;this.collectionError='';try{const r=await this.collectionCall('export',{sessionId:id});this.collectionMessage='已导出完整分析包：'+r.path;}catch(e){this.collectionError=e.message;}finally{this.collectionBusy=false;}},
  async collectionStop(){if(!this.collectionActive)return;const task=this.collectionActive.task;
   if(task==='emotion-video')await this.$refs.emotionCollector?.stop();else if(task==='cognitive-nback')await this.$refs.cognitiveCollector?.stop();else if(task==='intent-gallery')await this.$refs.intentCollector?.stop();else if(task==='attention')await this.attentionStop();else if(task==='ssvep')await this.closeSsvepStimulus();else if(task==='mi-online')await this.miStopOnline();
   else if(task==='mi-practice'){this.miPractice=false;this.miPracticeGeneration++;}else if(task==='legacy-reading')await this.textTaskStop('人工结束');
   else if(task.startsWith('robot-'))await this.$refs.robotCollector?.stop();else if(task==='emotion')await this.taskStopCollection('人工结束');else await this.$refs.researchCollector?.stop();
   await this.finishCollection(task,'aborted');
  },
 },
 watch:{activeTab(v){if(v!=='paradigm'&&this.collectionActive?.task==='attention')this.attentionStop();},paradigmPage(v){if(v!=='attention'&&this.collectionActive?.task==='attention')this.attentionStop();},collectionFailure(v){if(v&&this.collectionActive){if(this.attentionRunning)this.attentionStop();if(this.ssvepStimulusOpen)this.closeSsvepStimulus();if(this.miOnline)this.miStopOnline();if(this.miPractice){this.miPractice=false;this.miPracticeGeneration++;this.finishCollection('mi-practice','marker_error').catch(()=>{});}}},isRecording(v,old){if(old&&!v&&this.collectionActive&&!this.collectionBusy){this.collectionError='原始脑电录制已中断，请结束当前会话并检查数据';this.collectionFailure++;}}},
};
