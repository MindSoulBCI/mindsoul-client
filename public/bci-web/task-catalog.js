import {image32InputChannels, missingChannels} from './model-channel-coverage.js';
import {DEFAULT_BACKEND_BASE_URL} from './config.js';
import {predictionPayload,predictionLabel,predictionScores} from './task-results.js';
// Names and routes follow the supplied platform task list. Local pages use the shared EEG transport.
export const PLATFORM_TASKS = Object.freeze([
 {id:'eeg-text',name:'文字识别',local:'eeg-text',icon:'text',description:'中文关键词与意图想象采集',tag:'想象言语'},
 {id:'eeg-image',name:'图像识别',local:'eeg-image',icon:'image',description:'视觉刺激采集与图像重建',tag:'视觉范式'},
 {id:'attention',name:'专注力训练',local:'attention',icon:'focus',description:'个体校准与实时专注反馈',tag:'神经反馈'},
 {id:'typing',name:'SSVEP打字',local:'typing',icon:'keyboard',description:'注视选择与脑电字符确认',tag:'视觉诱发'},
 {id:'humanoid',name:'人形机器人',local:'humanoid',icon:'robot',description:'运动想象采集与指令预览',tag:'意图控制'},
 {id:'emotion',name:'情绪识别',local:'emotion',icon:'emotion',description:'情绪刺激采集与状态识别',tag:'状态识别'},
 {id:'eeg-fmri',name:'EEG → fMRI',local:'eeg-fmri',icon:'brain',description:'脑电文件处理与功能影像预测',tag:'跨模态预测'},
]);
export const OTHER_PLATFORM_TASKS = Object.freeze([
 {id:'content',name:'内容预测'}, {id:'seizure',name:'癫痫检测'},
 {id:'meg-eeg',name:'MEG → EEG'},
]);
const ICONS = {
 text:'M5 5h14M12 5v14M8 19h8',
 image:'M4 4h16v16H4zM4 16l5-5 4 4 3-3 4 4M15 8h.01',
 focus:'M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4M8 12h8m-4-4v8',
 keyboard:'M3 6h18v13H3zM7 10h.01M11 10h.01M15 10h.01M18 10h.01M7 14h.01M11 14h.01M15 14h3',
 robot:'M6 7h12v13H6zM12 3v4M9 11h.01M15 11h.01M9 16h6M3 10v6m18-6v6',
 emotion:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 9h.01M16 9h.01M8 14q4 5 8 0',
 motor:'M5 13V9a1.5 1.5 0 0 1 3 0V6a1.5 1.5 0 0 1 3 0v6-7a1.5 1.5 0 0 1 3 0v7-5a1.5 1.5 0 0 1 3 0v7l2-2q3 0 1 3l-4 6H9z',
 brain:'M12 4v16M12 6C8 0 3 5 6 8c-5 2-3 8 0 8-1 5 5 6 6 2M12 6c4-6 9-1 6 2 5 2 3 8 0 8 1 5-5 6-6 2',
};
export function taskIconPath(icon){return ICONS[icon]||ICONS.brain;}
export function receiptSummary(receipt) {
 const usage=receipt?.brain_token_usage,billing=receipt?.brain_token_billing;
 if(usage?.available===false)return usage.message||'Token 结算未确认';
 if(billing?.billingEnabled===true&&(billing.applied||billing.idempotent))return `已消费 ${Number(billing.amount||0).toLocaleString()} BrainToken`;
 if(billing?.billingEnabled===true&&billing.mode==='no_billable_usage')return '本次有效用量为 0';
 return '等待 Token 结算';

}
export const taskIntegrationMixin={
 data(){return {platformTasks:PLATFORM_TASKS,otherPlatformTasks:OTHER_PLATFORM_TASKS,tokenReceipt:null,tokenError:"",tokenBusy:false,tokenUnlisten:null,taskUsageModes:{},taskReceipts:{},usageModeBusy:false,
  attentionPanel:'feedback',imageCollectionMode:'intent',imagePredictionMode:'local32',taskModes:{},taskMode:'collection',taskWindowSeconds:10,taskResult:null,taskError:'',taskBusy:false,imageDisplayFailed:false,taskGeneration:0,
  taskStimulus:'',taskImageMetadata:null,taskStimulusLoading:false,taskStimulusActive:false,taskPresentedLabel:'',taskImage:'',taskSubject:'P001',taskRepetitions:10,taskDuration:6,taskRunning:false,taskTrial:0,taskCompletedTrials:0,taskSession:'',taskCue:'',taskTimer:null,
  taskModelStatus:null,taskSignalWarning:'',taskBaselineAt:0,taskBaselineStart:0,taskBaselineSource:'',taskBaselineRate:0,taskBaselineBusy:false};},
 computed:{
  integratedTask(){return this.platformTasks.find(t=>t.local===(this.paradigmPage==='ssvep'?'typing':this.paradigmPage));},
  usageTaskType(){if(this.paradigmPage==='humanoid'&&this.taskMode==='collection'&&this.robotParadigmKind==='mi')return 'MI';return {'intent-gallery':'EEG_IMAGE','eeg-text':'EEG_TEXT','eeg-image':'EEG_IMAGE',attention:'ATTENTION',typing:'SSVEP',ssvep:'SSVEP',humanoid:'HUMANOID',emotion:'EMOTION',mi:'MI','eeg-fmri':'EEG_FMRI'}[this.paradigmPage]||'MI';},
  currentUsageMode(){return 'meter';},
  usageModeLocked(){return this.usageModeBusy||this.taskBusy||this.miBusy||this.ssvepBusy||this.typingBusy||this.attentionRunning||this.taskRunning||this.miWB?.job?.state==='running';},
  tokenAmount(){const u=this.tokenReceipt?.brain_token_usage;const n=u?.billable_brain_tokens??u?.processed_brain_tokens;return Number.isFinite(n)?n.toLocaleString()+' Token':'用量';},
  tokenSummary(){return receiptSummary(this.tokenReceipt);},
  isImage32(){return this.paradigmPage==='eeg-image'&&this.imagePredictionMode==='local32';},
  taskResultText(){
   if(this.taskResult?.imageInputMode){
    const top=this.taskResult.candidates?.[0]?.sample_index;
    const source=this.taskResult.imageInputMode==='server_sample'?'服务内置样例':
     this.taskResult.eegSource==='offline_replay'?'回放 EEG':this.taskResult.eegSource==='simulator'?'模拟 EEG':'实时 EEG';
    return source+' · 第一候选 #'+top;
   }
   return this.taskResult?predictionLabel(this.taskResult):'';
  },
  taskResultImage(){
   const candidate=this.taskResult?.candidates?.[0]?.stimulus_image_url;
   if(this.taskResult?.imageInputMode){
    if(typeof candidate!=='string'||!candidate.startsWith('/eeg-image/stimulus/'))return '';
    try{
     const gallery=new URL(this.taskResult.imageGalleryOrigin||DEFAULT_BACKEND_BASE_URL);
     if(!['https:','http:'].includes(gallery.protocol))return '';
     const resolved=new URL(candidate,gallery);
     return resolved.origin===gallery.origin&&resolved.pathname.startsWith('/eeg-image/stimulus/')?resolved.href:'';
    }catch{return '';}
   }
   const url=predictionPayload(this.taskResult).image_url;
   if(typeof url!=='string')return '';
   try{const u=new URL(url,'http://182.150.59.12:8502');return ['http:','https:'].includes(u.protocol)?u.href:'';}catch{return '';}
  },
  taskResultScores(){
   if(this.taskResult?.imageInputMode)return this.taskResult.candidates.map(c=>({label:'候选 #'+c.sample_index+'（模型分数）',value:c.score}));
   return predictionScores(this.taskResult);
  },
  remoteTaskType(){return {'eeg-text':'EEG_TEXT','eeg-image':'EEG_IMAGE',emotion:'EMOTION'}[this.paradigmPage];},
  taskInputMismatch(){
   const labels=this.liveWaveformBuffer?.labels||[];
   if(this.isImage32){
    const missing=missingChannels(labels,image32InputChannels(labels));
    return missing.length?'缺少图像所需导联：'+missing.join('、'):'';
   }
   return this.remoteTaskType==='EEG_IMAGE'&&labels.length!==63?'图像重建需要 63 通道，当前 '+labels.length+' 通道':
    this.remoteTaskType==='EEG_TEXT'&&labels.length!==32?'文字模型需要 32 通道，当前 '+labels.length+' 通道':'';
  },
  taskIsRobot(){return ['exoskeleton','humanoid'].includes(this.paradigmPage);},
  taskCanPredict(){return !this.taskInputMismatch && this.pyStreaming && this.taskBaselineAt>0 && !this.taskBusy && !this.taskRunning && !this.taskBaselineBusy && !this.collectionActive && !this.collectionStarting;},
 },
 async mounted(){if(this.hasBridge)this.tokenUnlisten=await this.tauriGlobal.event.listen("brain_token_usage",e=>this.applyTokenReceipt(e.payload));},
 beforeUnmount(){this.tokenUnlisten?.();clearTimeout(this.taskTimer);this.taskGeneration++;if(this.taskImage)URL.revokeObjectURL(this.taskImage);},
 methods:{
  taskIconPath,
  applyTokenReceipt(receipt){
   const task=receipt?.task_type;if(!task)return;
   this.taskReceipts[task]=receipt;
   if(task!==this.usageTaskType)return;
   this.tokenReceipt=receipt;
   this.tokenError=receipt.brain_token_usage?.available===false?(receipt.brain_token_usage.message||'Token 结算失败'):'';
  },
  async loadUsageMode(){if(!this.hasBridge)return;const task=this.usageTaskType;try{const r=await this.tauriGlobal.core.invoke('prepare_model_usage',{taskType:task});this.taskUsageModes[task]=r.usageMode;if(task===this.usageTaskType)this.tokenError='';}catch(e){if(task===this.usageTaskType)this.tokenError=this.formatError(e);}},
  async changeUsageMode(event){if(this.usageModeLocked)return;const task=this.usageTaskType,selected=event.target.value;this.usageModeBusy=true;this.tokenError='';try{const r=await this.tauriGlobal.core.invoke('set_task_usage_mode',{taskType:task,usageMode:selected});this.taskUsageModes[task]=r.usageMode;this.tokenReceipt=null;delete this.taskReceipts[task];}catch(e){this.tokenError=this.formatError(e);}finally{event.target.value=this.currentUsageMode;this.usageModeBusy=false;}},
  async openPlatformTask(id){try{await this.tauriGlobal.core.invoke('open_platform_task',{task:id});}catch(e){this.taskError=this.formatError(e);}},
  async retryTokenUsage(){if(this.tokenBusy)return;this.tokenBusy=true;this.tokenError='';try{const result=await this.tauriGlobal.core.invoke('retry_model_usage');this.taskMessage=result.message;await this.loadUsageMode();}catch(e){this.tokenError=this.formatError(e);}finally{this.tokenBusy=false;}},
  async reportAttentionUsage(channels,rate,samples){
   return this.tauriGlobal.core.invoke('report_model_usage',{usage:{requestId:'attention-'+crypto.randomUUID(),taskType:'ATTENTION',channelCount:channels,samplingRateHz:rate,validSamples:samples,sourceType:/simulat|synthetic/i.test(String(this.pyDataSource))?'simulator':this.isReplayDevice?'offline_replay':'live_eeg'}});
  },
  async taskSelectImage(event){if(this.taskImage)URL.revokeObjectURL(this.taskImage);const file=event.target.files?.[0];this.taskImage=file?URL.createObjectURL(file):'';this.taskImageMetadata=null;if(!file)return;const selected=this.taskImage;this.taskStimulusLoading=true;try{const hash=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());if(this.taskImage===selected)this.taskImageMetadata={fileName:file.name,sha256:[...new Uint8Array(hash)].map(b=>b.toString(16).padStart(2,'0')).join('')};}finally{this.taskStimulusLoading=false;}},
  async taskRequest(path,payload={}){
   const response=await this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py',path,payload)});
   if(response.kind==='error')throw new Error(response.payload?.message||'任务请求失败');return response.payload;
  },
  async taskMarker(phase){
   const response=await this.taskRequest('/xr/marker/report',{markerId:this.taskSession+'-'+this.taskTrial+'-'+phase,markerType:phase,markerAt:Date.now(),paradigm:this.paradigmPage,trigger:'web',trialId:this.taskTrial,text:this.taskPresentedLabel||this.taskCue,meta:{subject:this.taskSubject,label:this.taskPresentedLabel,image:this.taskImageMetadata}});
   if(response.recordingWritten!==true)throw new Error('事件未确认写入录制');
  },
  async taskStartCollection(){
   if(this.taskRunning||!this.pyStreaming||this.taskBusy)return;if(this.taskStimulusLoading){this.taskError='刺激资源校验中，请稍候';return;}
   if(!this.taskSubject.trim()||!Number.isInteger(this.taskRepetitions)||this.taskRepetitions<1||this.taskRepetitions>200||!Number.isFinite(this.taskDuration)||this.taskDuration<2||this.taskDuration>60){this.taskError='请检查受试者、试次数与任务时长';return;}
   try{await this.beginCollection('emotion',{subject_id:this.taskSubject,stimulus:this.taskStimulus,image:this.taskImageMetadata,repetitions:this.taskRepetitions,duration_s:this.taskDuration});}catch(e){this.taskError=e.message;return;}
   this.taskSession='task-'+crypto.randomUUID();this.taskTrial=0;this.taskCompletedTrials=0;this.taskRunning=true;this.taskError='';const generation=++this.taskGeneration;
   const trial=async()=>{
    if(generation!==this.taskGeneration||!this.taskRunning)return;
    if(!this.pyStreaming||!this.isRecording){await this.taskStopCollection('采集中断');return;}
    this.taskTrial++;this.taskCue=this.taskIsRobot?['左手运动想象','右手运动想象','双脚运动想象','静息'][(this.taskTrial-1)%4]:this.taskStimulus.trim()||(this.paradigmPage==='emotion'?'观看情绪刺激':'观看图像刺激');
    this.taskPresentedLabel=this.taskCue;this.taskStimulusActive=true;const onsetAt=Date.now();
    try{await this.$nextTick();await this.taskMarker('STIM_ONSET');}catch(e){this.taskError=this.formatError(e);await this.taskStopCollection('标记失败');return;}
    this.taskTimer=setTimeout(async()=>{
     if(generation!==this.taskGeneration)return;
     try{this.taskCue='休息';this.taskStimulusActive=false;await this.$nextTick();await this.taskMarker('STIM_OFFSET');this.taskCompletedTrials++;if(this.taskTrial>=this.taskRepetitions){await this.taskStopCollection('完成');return;}await this.taskMarker('REST_ONSET');this.taskTimer=setTimeout(trial,2000);}
     catch(e){this.taskError=this.formatError(e);await this.taskStopCollection('标记失败');}
    },Math.max(0,this.taskDuration*1000-(Date.now()-onsetAt)));
   };await trial();
  },
  async taskStopCollection(reason='停止'){
   if(!this.taskRunning)return;this.taskRunning=false;this.taskGeneration++;clearTimeout(this.taskTimer);
   try{await this.$nextTick();if(this.taskStimulusActive)await this.taskMarker('STIM_OFFSET_ABORT');this.taskStimulusActive=false;await this.taskMarker('TASK_END');}catch(e){this.taskError=this.formatError(e);}this.taskCue=reason;await this.finishCollection('emotion',reason==='完成'?'completed':'aborted',{reason,completedTrials:this.taskCompletedTrials});
  },
  async taskCheckBaseline(){
   if(this.taskBaselineBusy||this.taskBusy||!this.pyStreaming)return;this.taskBaselineBusy=true;this.taskError='';
   try{this.taskSignalWarning='';const state=await this.taskRequest('/bci/device/signal-diagnostic');const channels=state.channels||[];
    if(!channels.length)throw new Error('尚未收到有效 EEG，请先开始采集');
    let wanted = this.taskIsRobot ? this.miWB?.model?.channels : null;
    if (this.isImage32) {
     const labels = channels.map(c => c.channel);
     const usable = channels.filter(c => Number.isFinite(c.std) && c.std >= .01 && Number.isFinite(c.peakToPeak));
     const required = image32InputChannels(labels, usable.map(c => c.channel));
     const missing = missingChannels(labels, required);
     if (missing.length) throw Error('缺少图像所需导联或有效的替代信号：'+missing.join('、'));
     wanted = required.map(name => name.toUpperCase());
    }
    const selected=wanted?channels.filter(c=>wanted.includes(c.channel.trim().toUpperCase())):channels;
    if(wanted&&selected.length!==wanted.length)throw new Error('当前 MI 模型所需通道未全部接入');
    const invalid=selected.filter(c=>!Number.isFinite(c.std)||!Number.isFinite(c.peakToPeak));
    const flat=selected.filter(c=>Number.isFinite(c.std)&&c.std<.01);
    if(invalid.length)throw new Error('无效数值通道：'+invalid.map(c=>c.channel).join('、'));
    if(flat.length)throw new Error('平线通道：'+flat.map(c=>c.channel).join('、')+'；请检查对应电极绑定与接触');
    this.taskSignalWarning=selected.some(c=>c.peakToPeak>500)?'部分通道幅度偏大，建议检查电极；此项不再作为统一阻断条件':'';
    this.taskBaselineAt=Date.now();this.taskBaselineSource=this.pyDataSource;this.taskBaselineRate=state.samplingRate;
   }catch(e){this.taskBaselineAt=0;this.taskError=this.formatError(e);}finally{this.taskBaselineBusy=false;}
  },
  async taskCheckModel(){if(!this.remoteTaskType)return;this.taskBusy=true;try{this.taskModelStatus=await this.taskRequest('/bci/model/status',{taskType:this.remoteTaskType,imageVariant:this.imagePredictionMode});}catch(e){this.taskModelStatus={connected:false,message:this.formatError(e)};}finally{this.taskBusy=false;}},
  async taskImageSample(){
   if(this.taskBusy||!this.isImage32)return;
   this.taskBusy=true;this.taskError='';this.taskResult=null;this.imageDisplayFailed=false;
   try{
    const result=await this.taskRequest('/bci/model/image32/sample');
    if(this.isImage32)this.taskResult=result;
   }catch(e){this.taskError=this.formatError(e);}finally{this.taskBusy=false;}
  },
  async taskPredict(){
   if(!this.taskCanPredict)return;this.taskBusy=true;this.taskError='';this.taskResult=null;this.imageDisplayFailed=false;
   const page=this.paradigmPage,source=this.pyDataSource,taskType=this.remoteTaskType,imageVariant=this.imagePredictionMode;
   try{
    const seconds=this.taskIsRobot?Number(this.miConfig?.durations?.imagery||4):Number(this.taskWindowSeconds);
    if(this.isImage32){
     await this.beginCollection('model-'+page,{taskName:'ATMS32 图像匹配',windowSeconds:1,
      preprocessing:'experimental_live_v1',labels:'model_predictions_not_ground_truth'});
     await this.collectionEvent('MODEL_WINDOW_REQUEST',{windowSeconds:1,timing:'software_stream_boundary'});
    }else await this.recordModelWindow('model-'+page,seconds);
    if(this.paradigmPage!==page||this.pyDataSource!==source||!this.pyStreaming)throw Error('任务或设备已切换，请重新采集');
    if(this.taskIsRobot){const p=await this.miCall('predict',{minScore:this.miMinScore,usageTask:page==='humanoid'?'HUMANOID':'EXOSKELETON'});this.taskResult={...p,commandPreview:({left:'左侧动作',right:'右侧动作',feet:'下肢动作',rest:'停止',uncertain:'不输出指令'})[p.label]||'不输出指令',hardwareExecuted:false};}
    else {const result=await this.taskRequest('/bci/model/predict',{taskType,imageVariant,windowSeconds:seconds});
     if(this.paradigmPage!==page||this.pyDataSource!==source||!this.pyStreaming)throw Error('识别期间任务或设备已切换');
     this.taskResult=result;}
    await this.collectionEvent('MODEL_RESULT',{result:this.taskResult,not_ground_truth:true});
   }catch(e){this.taskError=this.formatError(e);}finally{await this.finishCollection('model-'+page,this.taskError?'failed':'completed',{error:this.taskError}).catch(e=>{this.taskError=this.formatError(e);});this.taskBusy=false;}
  },
 },
 watch:{
  async activeTab(value){if(value!=='paradigm'&&this.taskRunning)await this.taskStopCollection('离开任务页面');},
  paradigmPage(){this.taskModelStatus=null;this.taskSignalWarning='';if(this.paradigmPage==='emotion')this.taskWindowSeconds=30;else if(this.paradigmPage==='eeg-image')this.taskWindowSeconds=1;else this.taskWindowSeconds=10;this.tokenReceipt=this.taskReceipts[this.usageTaskType]||null;this.tokenError="";this.loadUsageMode();this.taskBaselineAt=0;this.taskResult=null;this.taskError='';if(this.taskRunning)this.taskStopCollection('切换任务');},
  imagePredictionMode(){this.taskModelStatus=null;this.taskResult=null;this.taskError='';},
  pyStreaming(value){if(!value){this.taskBaselineAt=0;this.taskResult=null;if(this.taskRunning)this.taskStopCollection('采集中断');}},
  pyDataSource(){this.taskBaselineAt=0;this.taskResult=null;},
  isRecording(value){if(!value&&this.taskRunning)this.taskStopCollection('录制已结束');},
 },
};
