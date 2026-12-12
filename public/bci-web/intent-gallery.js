const INTENT_IDS=[26,95,94,80];
const OPENING_REST_MS=60000;
const BLANK_MS=750;
const MIN_VIEW_MS=2000;
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

export function intentSchedule(ids, repeats, random=Math.random){
 if(ids.length<2||!Number.isInteger(repeats)||repeats<2||repeats>100)throw Error('每类次数需为 2–100 的整数');
 return Array.from({length:repeats},(_,block)=>{const order=[...ids];for(let i=order.length-1;i>0;i--){const j=Math.floor(random()*(i+1));[order[i],order[j]]=[order[j],order[i]];}return order.map(target=>({target,block:block+1}));}).flat().map((r,i)=>({...r,trial:i+1}));
}
export const IntentGallery={
 data(){return {subject:'P001',name:'',repeats:12,profiles:[],profileId:'',gallery:[],plan:[],events:[],results:[],index:0,mode:'calibrate',state:'idle',phase:'idle',error:'',runId:'',generation:0,preparing:false,images:new Map(),currentImage:'',arming:false,pendingMode:'calibrate',advanceKey:'Space',advancePressed:false,healthTimer:0};},
 computed:{host(){return this.$root;},locked(){return !['idle','done','stopped'].includes(this.state)||this.preparing;},running(){return this.state==='running';},trial(){return this.plan[this.index];},current(){return this.gallery.find(r=>Number(r.stimulus_id)===this.trial?.target);},correct(){return this.results.filter(r=>r.target===r.prediction).length;},rejected(){return this.results.filter(r=>r.prediction===null).length;}},
 async mounted(){
  this.keyHandler=e=>{
   if(e.code==='Escape'&&this.locked){e.preventDefault();this.stop('Esc 中止');return;}
   if(e.code==='Space'&&this.state==='briefing'&&!['INPUT','SELECT','BUTTON','TEXTAREA'].includes(e.target?.tagName)){
    e.preventDefault();if(!e.repeat)this.start(this.pendingMode,true);return;
   }
   if(e.code===this.advanceKey&&this.running){
    e.preventDefault();
    if(!e.repeat&&this.phase==='advance'&&e.timeStamp>=this.advanceReadyAt)this.advancePressed=true;
   }
  };
  this.keyupHandler=e=>{
   if(e.code!==this.advanceKey||!this.advancePressed)return;
   this.advancePressed=false;
   if(this.running&&this.phase==='advance'){e.preventDefault();this.advance();}
  };
  this.hidden=()=>{if(document.hidden&&this.locked)this.stop('窗口切到后台');};
  this.fullChanged=()=>{if(this.wasFull&&!document.fullscreenElement){this.wasFull=false;if(this.locked)this.stop('退出全屏');}};
  document.addEventListener('fullscreenchange',this.fullChanged);
  document.addEventListener('keydown',this.keyHandler,true);
  document.addEventListener('keyup',this.keyupHandler,true);
  document.addEventListener('visibilitychange',this.hidden);
  try{
   const r=await fetch('./intent-assets/gallery.json');
   if(!r.ok)throw Error('图库加载失败');
   this.gallery=await r.json();await this.reload();
  }catch(e){this.error=e.message;}
 },
 beforeUnmount(){
  this.stop('离开任务页面');
  document.removeEventListener('fullscreenchange',this.fullChanged);
  document.removeEventListener('keydown',this.keyHandler,true);
  document.removeEventListener('keyup',this.keyupHandler,true);
  document.removeEventListener('visibilitychange',this.hidden);
 },
 watch:{'host.activeTab'(v){if(v!=='paradigm'&&this.locked)this.stop('切换页面');},'host.collectionFailure'(v){if(v&&this.running)this.stop('事件写入失败');},'host.acquisitionGapCount'(){if(this.running)this.stop('脑电数据缺口');},'host.pyStreaming'(v){if(!v&&this.running)this.stop('脑电中断');},'host.isRecording'(v){if(!v&&this.running)this.stop('录制中断');},subject(){this.profileId='';}},
 methods:{
  async call(action,p={}){return this.host.taskRequest('/bci/intent/'+action,{runId:this.runId,usageTask:'EEG_IMAGE',...p});},
  async reload(){this.profiles=(await this.call('list')).profiles;},
  async emit(type,meta={}){const row={type,trial_id:this.trial?.trial||0,target:this.trial?.target,concept:this.current?.concept,mode:this.mode,valid:true,at:Date.now(),...meta};this.events.push(row);await this.host.collectionEvent(type,row,row.at);return row;},
  async painted(){await this.$nextTick();await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));},
  async full(){try{await this.$refs.stage.requestFullscreen();this.wasFull=true;}catch(e){this.error='无法进入全屏：'+e.message;}},
  async start(mode,confirmed=false){
   if(this.preparing||!this.gallery.length)return;
   if(!confirmed){
    if(this.locked)return;
    this.pendingMode=mode;this.state='briefing';this.error='';
    this.$nextTick(()=>this.$refs.beginButton?.focus());
    return;
   }
   if(this.state!=='briefing')return;
   this.preparing=true;this.error='';const generation=++this.generation;
   this.mode=mode;this.runId='';this.events=[];this.results=[];this.index=0;this.advancePressed=false;
   try{
    if(!this.subject.trim())throw Error('请填写被试编号');
    if(mode==='test'&&!this.profileId)throw Error('请选择该被试的校准模板');
    if(mode==='practice'){
     this.plan=intentSchedule(INTENT_IDS,2).slice(0,INTENT_IDS.length);
    }else this.plan=intentSchedule(INTENT_IDS,Number(this.repeats));
    for(const id of INTENT_IDS){
     const row=this.gallery.find(r=>Number(r.stimulus_id)===id);
     if(!row)throw Error('图库缺少刺激 '+id);
     const image=new Image();image.src=new URL('./intent-assets/'+row.file,location.href).href;
     await image.decode();this.images.set(id,image.src);
     for(const trial of this.plan.filter(item=>item.target===id))Object.assign(trial,{concept:row.concept,file:row.file});
    }
    if(generation!==this.generation)return;
    if(generation!==this.generation)return;
    const taskName=mode==='practice'?'意图图库练习':mode==='calibrate'?'意图匹配校准':'意图匹配测试';
    await this.host.beginCollection('intent-gallery',{subject_id:this.subject,taskName,mode,profileId:mode==='test'?this.profileId:null,
     repetitionsPerClass:mode==='practice'?1:this.repeats,ids:INTENT_IDS,openingRestSeconds:OPENING_REST_MS/1000,
     blankSeconds:BLANK_MS/1000,minViewSeconds:MIN_VIEW_MS/1000,windowSeconds:mode==='practice'?null:1,
     advanceKey:this.advanceKey,markerTiming:'software_present_to_next_received_sample'},this.plan);
    if(generation!==this.generation){await this.host.finishCollection('intent-gallery','aborted',{reason:'准备期间取消'});return;}
    if(mode!=='practice'){
     const r=await this.call('begin',{subject:this.subject,mode,profileId:this.profileId});
     if(generation!==this.generation)return;
     this.runId=r.runId;
    }
    this.state='running';this.phase='baseline';this.preparing=false;
    this.healthTimer=setInterval(()=>{
     if(!this.host.eegLastFrameAt||performance.now()-this.host.eegLastFrameAt>3000)this.stop('脑电数据接收超时');
    },500);
    await this.painted();if(generation!==this.generation)return;
    const restOnset=performance.now();
    await this.emit('INTENT_SESSION_START',{trial_id:0,target:null,concept:null});
    if(generation!==this.generation)return;
    await this.emit('OPENING_REST_ONSET',{trial_id:0,target:null,concept:null,planned_duration_s:OPENING_REST_MS/1000,exclude_from_training:true,at:Math.round(performance.timeOrigin+restOnset)});
    await wait(Math.max(0,restOnset+OPENING_REST_MS-performance.now()));if(generation!==this.generation)return;
    await this.emit('OPENING_REST_OFFSET',{trial_id:0,target:null,concept:null,exclude_from_training:true});
    await this.next(generation);
   }catch(e){if(generation===this.generation){this.error=e.message||String(e);await this.stop('开始失败');}}
   finally{this.preparing=false;}
  },
  async next(generation=this.generation){
   if(generation!==this.generation||!this.running)return;
   try{
    this.phase='blank';this.currentImage='';await this.painted();
    if(generation!==this.generation)return;
    const blankOnset=performance.now();
    await this.emit('BLANK_ONSET',{planned_duration_s:BLANK_MS/1000});
    await wait(Math.max(0,blankOnset+BLANK_MS-performance.now()));if(generation!==this.generation||!this.running)return;
    this.currentImage=this.images.get(this.trial.target);this.phase='image';await this.painted();
    if(generation!==this.generation)return;
    const shown=performance.now();
    const marker=this.emit('IMAGE_ONSET',{at:Math.round(performance.timeOrigin+shown)});
    if(this.mode!=='practice'){
     await Promise.all([marker,this.call('arm',{trial:this.trial.trial,target:this.trial.target})]);
     if(generation!==this.generation)return;
     await this.emit('EEG_WINDOW_START');
     await wait(1250);if(generation!==this.generation||!this.running)return;
     const result=await this.call(this.mode==='calibrate'?'capture':'predict',{trial:this.trial.trial});
     if(generation!==this.generation||!this.running)return;
     if(!result.ready)throw Error('连续脑电窗口不足；当前试次未完成');
     await this.emit('EEG_WINDOW_END',{samples:result.samples});
     if(this.mode==='test'){
      this.results.push(result);await this.emit('MATCH_RESULT',result);
     }
    }else await marker;
    await wait(Math.max(0,shown+MIN_VIEW_MS-performance.now()));
    if(generation!==this.generation)return;
    this.advancePressed=false;this.advanceReadyAt=Infinity;this.phase='advance';await this.painted();
    if(generation!==this.generation)return;
    this.advanceReadyAt=performance.now();await this.emit('ADVANCE_PROMPT');
   }catch(e){if(generation===this.generation){this.error=e.message||String(e);await this.stop('采集或结算失败');}}
  },
  async advance(){
   if(!this.running||this.phase!=='advance'||this.arming)return;
   this.arming=true;this.phase='transition';
   const generation=this.generation;
   try{
    await this.emit('ADVANCE_KEY',{key:this.advanceKey});
    if(generation!==this.generation)return;
    await this.emit('TRIAL_END');
    if(generation!==this.generation)return;
    this.index++;if(this.index>=this.plan.length)await this.finish();else await this.next();
   }catch(e){if(generation===this.generation){this.error=e.message;await this.stop('事件写入失败');}}
   finally{this.arming=false;}
  },
  async finish(){const generation=this.generation;clearInterval(this.healthTimer);this.state='saving';this.currentImage='';this.phase='idle';try{
    if(this.mode==='calibrate'){const result=await this.call('train',{name:this.name||this.subject+'_意图匹配'});if(generation!==this.generation)return;this.profileId=result.profileId;await this.emit('CALIBRATION_SAVED',{profileId:result.profileId,name:result.name});await this.reload();}
    if(generation!==this.generation)return;await this.emit('INTENT_SESSION_END');await this.host.finishCollection('intent-gallery','completed',{mode:this.mode,trials:this.index,correct:this.correct,rejected:this.rejected,profileId:this.profileId},this.events);this.state='done';
   }catch(e){this.error=e.message;this.state='running';await this.stop('保存或结算失败');}
  },
  async stop(reason='人工结束'){if(!this.locked&&!this.preparing&&this.host.collectionActive?.task!=='intent-gallery')return;this.generation++;clearInterval(this.healthTimer);this.advancePressed=false;this.state='stopping';this.phase='idle';this.currentImage='';try{if(this.host.collectionActive?.task==='intent-gallery'){await this.emit('INTENT_ABORT',{reason,valid:false});await this.host.finishCollection('intent-gallery','aborted',{reason,mode:this.mode,completedTrials:this.index,profileId:this.profileId},this.events);}}catch(e){this.error=e.message;}finally{this.state='stopped';}},
 },
 template:`<section class="research-workspace"><div class="research-layout"><aside class="robot-settings"><fieldset :disabled="locked"><label>被试编号<input v-model="subject" /></label><label>模板名称<input v-model="name" :placeholder="subject+'_意图匹配'" /></label><label>每类次数<input type="number" v-model.number="repeats" min="2" max="100" /></label><label>换图键<select v-model="advanceKey"><option value="Space">空格</option><option value="Enter">回车</option></select></label><label>校准模板<select v-model="profileId"><option value="">请选择</option><option v-for="p in profiles.filter(p=>p.subject===subject)" :value="p.id">{{p.name}}</option></select></label></fieldset><p>洗手、看书、听音乐、开风扇 · 四类图片观看匹配</p><p>自然看图，不说话、不模仿动作。请睁眼注视 60 秒。换图提示出现后，按一下并松开换图键；Esc 结束。</p><div class="button-row"><button class="secondary-btn" :disabled="locked||!host.pyStreaming" @click="start('practice')">练习并录制</button><button class="primary-btn" :disabled="locked||!host.pyStreaming" @click="start('calibrate')">开始校准并录制</button><button class="secondary-btn" :disabled="locked||!host.pyStreaming||!profileId" @click="start('test')">独立测试并录制</button></div></aside><div><div class="card-head"><h3>被试画面</h3><button class="quiet-link" @click="full">全屏 ↗</button></div><div class="research-stage intent-stage" ref="stage" style="background:white;aspect-ratio:16/9;position:relative;display:flex;align-items:center;justify-content:center"><img v-if="currentImage" :src="currentImage" style="width:auto;height:70%;max-width:80%;object-fit:contain" alt="实验刺激" /><p v-if="phase==='advance'" style="position:absolute;bottom:3%;color:black">{{advanceKey==='Space'?'空格':'回车'}} · 按下并松开后换图</p><span v-if="phase==='baseline'" class="intent-fixation">+</span><button v-if="state==='briefing'" ref="beginButton" class="primary-btn" :disabled="preparing" @click="start(pendingMode,true)">{{preparing?'正在准备…':'开始 · 空格'}}</button><p v-else-if="!running" style="color:black">{{state==='saving'?'正在保存':state==='done'?'本轮完成':'准备就绪后由实验员开始'}}</p></div><div class="button-row"><button class="secondary-btn" :disabled="!locked" @click="stop()">结束并保存</button><span>{{mode==='practice'?'练习':mode==='calibrate'?'校准':'独立测试'}} · {{Math.min(index+1,plan.length)}} / {{plan.length}}</span></div><p v-if="mode==='test'">已匹配 {{results.length}} · 正确 {{correct}} · 拒识 {{rejected}}</p><p v-if="error" class="mi-error" role="alert">{{error}}</p></div></div></section>`
};
