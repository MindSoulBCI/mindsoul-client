import {focusFeatures,focusScore,robustMean} from './attention-engine.js';
export const attentionMixin = {
 data(){return {attentionEngine:'v1',attentionChannel:'',attentionRunning:false,attentionPhase:'idle',attentionValues:[],attentionRelaxed:null,attentionTasked:null,attentionScore:null,attentionFeatures:null,attentionMessage:'先连接设备并启动采集',attentionLastAt:0,attentionAcceptedAt:0,attentionPhaseStartedAt:0,attentionUpdatedAt:0,attentionSmoothed:null,attentionMeterBusy:false};},
 computed:{
  attentionChannelChoices(){return this.liveWaveformBuffer?.labels||[];},
  attentionState(){if(this.attentionScore===null)return '尚未校准';return this.attentionScore>=75?'相对较高':this.attentionScore>=40?'中等':'相对较低';},
  attentionDataSource(){return this.isReplayDevice?'离线回放':this.pyDataSource||'实时数据';},
  attentionElapsed(){return Math.max(0,Math.floor((this.attentionUpdatedAt-this.attentionPhaseStartedAt)/1000));},
 },
 methods:{
  async attentionStartPhase(phase){
   if(!this.pyStreaming||!this.hasBridge){this.attentionMessage='需要先连接并启动实时 EEG 数据采集';return;}
   if(this.attentionEngine==='v1'&&!this.attentionChannel){this.attentionMessage='请先选择实际连接的单个 EEG 通道';return;}
   if(this.attentionEngine==='v1')phase='online';
   if(phase==='relax'){this.attentionRelaxed=null;this.attentionTasked=null;this.attentionScore=null;this.attentionSmoothed=null;}
   if(phase==='focus'&&this.attentionRelaxed===null){this.attentionMessage='请先完成放松基线';return;}
   try{await this.beginCollection('attention',{conditions:['relax','focus','online'],calibrationWindows:20});}catch(e){this.attentionMessage=e.message;return;}
   this.attentionPhase=phase;this.attentionValues=[];this.attentionLastAt=0;this.attentionPhaseStartedAt=Date.now();this.attentionUpdatedAt=Date.now();this.attentionRunning=true;
   this.attentionMessage=phase==='relax'?'放松阶段：睁眼保持平静，约 20 秒':phase==='focus'?'专注阶段：睁眼持续进行心算，约 20 秒':'实时分析中';
   await this.$nextTick();try{await this.collectionEvent('ATTENTION_PHASE_START',{phase});}catch(e){this.attentionMessage=e.message;await this.attentionStop();}
  },
  async attentionStop(){const phase=this.attentionPhase;this.attentionRunning=false;this.attentionPhase='idle';this.attentionScore=null;this.attentionSmoothed=null;this.attentionMessage='已停止实时反馈';if(this.collectionActive?.task==='attention'){try{await this.collectionEvent('ATTENTION_PHASE_END',{phase});await this.finishCollection('attention','completed',{relaxed:this.attentionRelaxed,focused:this.attentionTasked});}catch(e){this.attentionMessage=e.message;}}},
  async attentionOnFrame(){
   if(!this.attentionRunning||!this.pyStreaming||this.activeTab!=='paradigm'||this.paradigmPage!=='attention')return;
   const now=Date.now();if(this.attentionMeterBusy||now-this.attentionLastAt<950)return;
   this.attentionLastAt=now;this.attentionUpdatedAt=now;
   if(this.attentionEngine==='v1'){
    this.attentionMeterBusy=true;
    try{
     const r=await this.taskRequest('/bci/attention/predict',{taskType:'ATTENTION',channel:this.attentionChannel});
     if(!this.attentionRunning)return;
     if(!r.valid){this.attentionScore=null;this.attentionMessage='当前窗口信号无效，请检查电极接触';return;}
     this.attentionScore=Math.round(r.score);
     this.attentionMessage=r.model+' · '+r.channel+' · 单通道 4 秒窗（跨设备使用需验证）';
     this.collectionEvent('ATTENTION_V1_VALUE',{model:r.model,channel:r.channel,score:r.score,sourceSamplingRateHz:r.sourceSamplingRateHz,modelSamplingRateHz:r.modelSamplingRateHz}).catch(()=>{});
    }catch(e){await this.attentionStop();this.attentionMessage=this.formatError(e);}
    finally{this.attentionMeterBusy=false;}
    return;
   }
   const f=focusFeatures(this.liveWaveformBuffer);this.attentionFeatures=f;
   if(!f.ok){this.attentionMessage=f.reason; if(this.attentionPhase==='online'){this.attentionScore=null;this.attentionSmoothed=null;}return;}
   this.attentionMeterBusy=true;
   try{await this.reportAttentionUsage(f.channels,Number(this.liveWaveformBuffer.samplingRate),Math.ceil(Number(this.liveWaveformBuffer.samplingRate)*4));}
   catch(e){this.attentionStop();this.tokenError='Token 结算失败：'+this.formatError(e);this.attentionMessage=this.tokenError;return;}
   finally{this.attentionMeterBusy=false;}
   if(!this.attentionRunning)return;
   if(this.attentionPhase==='relax'||this.attentionPhase==='focus'){
    this.attentionValues.push(f.raw);
    this.attentionMessage=(this.attentionPhase==='relax'?'放松基线':'专注校准')+'：已采集 '+this.attentionValues.length+'/20 个有效窗口';
    if(this.attentionValues.length>=20){
      const val=robustMean(this.attentionValues);await this.collectionEvent('ATTENTION_CALIBRATION_END',{phase:this.attentionPhase,windows:this.attentionValues.length,value:val}).catch(()=>{});
      if(this.attentionPhase==='relax'){this.attentionRelaxed=val;this.attentionPhase='idle';this.attentionRunning=false;this.attentionMessage='放松基线已完成，请开始专注校准';}
      else{this.attentionTasked=val;this.attentionPhase='idle';this.attentionRunning=false;
       const gap=val-this.attentionRelaxed;
       this.attentionMessage=gap>=0.08?'校准完成，可启动实时反馈':'两阶段未形成可靠区分，请重新校准（频谱比值差不足）';}
    }
   }else if(this.attentionPhase==='online'){
    const score=focusScore(f.raw,this.attentionRelaxed,this.attentionTasked);
    if(score===null){this.attentionScore=null;this.attentionSmoothed=null;this.attentionMessage='个体校准无效，请重新校准';return;}
    this.attentionSmoothed=this.attentionSmoothed===null?score:0.75*this.attentionSmoothed+0.25*score;
    this.attentionScore=Math.round(this.attentionSmoothed);this.collectionEvent('ATTENTION_FEEDBACK_VALUE',{phase:'online',score:this.attentionScore,raw:f.raw}).catch(()=>{});
    this.attentionMessage='实时 EEG · 相对专注指数（非绝对专注概率）';
   }
  },
  attentionAnimationLoaded(){this.attentionSendAnimation();},
  attentionSendAnimation(){const w=this.$refs.attentionRasengan?.contentWindow;if(w)w.postMessage({type:'rasengan-focus',value:this.attentionScore??0},location.origin);},
 },
 watch:{attentionScore(){this.$nextTick(()=>this.attentionSendAnimation());},pyStreaming(v){if(!v&&this.attentionRunning)this.attentionStop();},paradigmPage(v){if(v!=='attention'&&this.attentionRunning)this.attentionStop();}}
};
