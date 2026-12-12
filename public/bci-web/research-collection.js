import {textSchedule,imageSchedule,hashSeed,PresentationClock} from './research-design.js';
export const ResearchCollection={
 props:{kind:{type:String,required:true}},
 data(){return {design:null,subject:'sub-001',session:'ses-01',seed:20261116,selection:'both',baselineSeconds:120,plan:[],events:[],index:0,attempt:0,phaseIndex:0,phase:'idle',status:'idle',error:'',preparing:false,mode:'practice',frame:0,clock:null,images:new Map(),phaseRow:null,trialStart:0,gateAt:0,minBreak:0,now:performance.now(),target:null,score:{hits:0,misses:0,falseAlarms:0},widthCm:53,viewDistanceCm:70,imageAngle:8,refreshHz:0,sessionTask:'',notes:'',initialBaseline:false,finishing:false,practiceApproved:false,pendingPractice:false};},
 computed:{host(){return this.$root;},isImage(){return this.kind==='eeg-image';},title(){return this.isImage?'图像识别':'文字识别';},running(){return this.status==='running';},locked(){return ['running','paused','break'].includes(this.status)||this.finishing;},trial(){return this.plan[this.index];},progress(){return this.plan.length?`${Math.min(this.index+1,this.plan.length)} / ${this.plan.length}`:'待开始';},gateTitle(){if(this.status==='done'&&this.mode==='practice')return '练习完成';return ({briefing:'采集准备',paused:'已暂停 · 当前试次将重做',break:this.index===0&&!this.isImage?'开始第一区块':'区块完成',done:'采集完成，脑电已保存',stopped:'已结束并保存'})[this.status]||'被试画面';},breakRemaining(){this.now;return Math.max(0,Math.ceil((this.gateAt+this.minBreak*1000-performance.now())/1000));}},
 async mounted(){this.clock=new PresentationClock();this.keyHandler=e=>{if(['INPUT','TEXTAREA','SELECT'].includes(e.target?.tagName))return;if(e.code==='Escape'&&this.running){e.preventDefault();this.pause('Esc 暂停');}else if(e.code==='Space'&&this.isImage&&this.running){e.preventDefault();e.stopPropagation();if(!e.repeat)this.response(e);}};this.visibilityHandler=()=>{if(document.hidden)this.pause('页面切到后台');};this.fullHandler=()=>{if(this.wasFull&&!document.fullscreenElement){this.wasFull=false;this.pause('退出全屏');}};document.addEventListener('keydown',this.keyHandler,true);document.addEventListener('visibilitychange',this.visibilityHandler);document.addEventListener('fullscreenchange',this.fullHandler);try{const r=await fetch('./research-assets/design.json');if(!r.ok)throw Error('刺激配置加载失败');this.design=await r.json();}catch(e){this.error=e.message;}this.loop();},
 beforeUnmount(){if(this.locked)this.stop('离开任务页面');cancelAnimationFrame(this.frame);document.removeEventListener('keydown',this.keyHandler,true);document.removeEventListener('visibilitychange',this.visibilityHandler);document.removeEventListener('fullscreenchange',this.fullHandler);},
 watch:{subject(){this.practiceApproved=false;},session(){this.practiceApproved=false;},selection(){this.practiceApproved=false;},'host.activeTab'(v){if(v!=='paradigm'&&this.locked)this.stop('切换主页面');},'host.collectionFailure'(v){if(v)this.pause('事件写入失败');},'host.acquisitionGapCount'(){this.pause('脑电数据缺口');},'host.isRecording'(v){if(!v)this.pause('录制中断');}},
 methods:{
  async full(){try{await this.$refs.stage.requestFullscreen();this.wasFull=true;this.draw();}catch{this.error='无法进入全屏，请检查窗口权限';}},
  async prepareImages(){const manifest=this.design.image_manifest;const cache=new Map();for(const s of manifest){const image=new Image();image.src=new URL('./research-assets/'+s.file,location.href).href;await image.decode();cache.set(s.stimulus_id,image);}this.images=cache;},
  async measureRefresh(){const times=[];return new Promise(resolve=>{const tick=t=>{times.push(t);if(times.length<61)requestAnimationFrame(tick);else resolve(60000/(times[60]-times[0]));};requestAnimationFrame(tick);});},
  async start(practice,confirmed=false){if(this.locked||this.preparing||!this.design)return;if(!confirmed){this.pendingPractice=practice;this.status='briefing';this.draw();return;}this.preparing=true;this.error='';try{
   if(!/^sub-[A-Za-z0-9]+\d$/.test(this.subject)||!/^ses-[A-Za-z0-9]+$/.test(this.session)||!Number.isInteger(Number(this.seed))||this.baselineSeconds<0||this.baselineSeconds>120||!Number.isFinite(Number(this.baselineSeconds)))throw Error('请填写 sub-001、ses-01 形式编号和整数随机种子');
   if(!practice&&document.fullscreenElement!==this.$refs.stage){await this.full();if(document.fullscreenElement!==this.$refs.stage)throw Error('请进入全屏后开始正式采集');}
   this.mode=practice?'practice':'formal';this.plan=this.isImage?imageSchedule(this.design,this.subject,this.session,this.seed,practice):textSchedule(this.design,this.subject,this.session,this.seed,practice,this.selection);
   if(this.isImage){if(![this.widthCm,this.viewDistanceCm,this.imageAngle].every(v=>Number.isFinite(Number(v))&&Number(v)>0))throw Error('请检查屏幕尺寸和观看距离');if(!this.images.size)await this.prepareImages();this.refreshHz=await this.measureRefresh();if(!practice&&(this.refreshHz<50||this.refreshHz>250))throw Error('显示刷新率检查未通过');}
   this.sessionTask=this.isImage?'image-rsvp':'chinese-text';await this.host.beginCollection(this.sessionTask,{subject_id:this.subject,session_id:this.session,mode:this.mode,base_seed:this.seed,derived_seed:hashSeed(this.subject,this.session,this.seed),task_selection:this.selection,display:{refreshHz:this.refreshHz,screenWidthCm:this.widthCm,viewDistanceCm:this.viewDistanceCm,imageAngle:this.imageAngle},config:this.isImage?{...(practice?this.design.image_pilot_config:this.design.image_config),lsl_enabled:false,parallel_port_enabled:false,marker_backend:'client_protocol'}:{...this.design.text_config,trigger:{...this.design.text_config.trigger,backend:'client_protocol'},protocol:'chinese_eeg_text_collection_uploaded'}},this.plan);
   this.events=[];this.index=0;this.attempt=0;this.target=null;this.score={hits:0,misses:0,falseAlarms:0};this.status='running';
   this.initialBaseline=!practice&&(this.isImage?this.baselineSeconds>0:true);
   this.phase='idle';this.emit('EXPERIMENT_START',{},this.isImage?0:this.design.text_triggers.experiment_start);
   if(this.initialBaseline)this.openingRest();
   else this.startBlock();
  }catch(e){this.error=e.message;this.status='idle';if(this.host.collectionActive?.task===this.sessionTask)await this.host.finishCollection(this.sessionTask,'start_failed',{error:e.message}).catch(()=>{});}finally{this.preparing=false;}},
  emit(type,extra={},code=0){const t=performance.now(),trial=this.initialBaseline?null:this.trial;const row={type,subject_id:this.subject,session_id:this.session,mode:this.mode,trial_id:trial?.trial_id??0,block:trial?.block,block_type:trial?.block_type,block_within_task:trial?.block_within_task,attempt:this.attempt,phase:this.phase,actual_onset_ms:t,epoch_ms:performance.timeOrigin+t,planned_duration_s:this.clock?.duration??'',valid:null,marker_written:null,...(trial?{class_id:trial.class_id,stimulus_text:trial.stimulus_text||trial.class_name_zh,condition:trial.condition,task:trial.task,stimulus_id:trial.stimulus_id,concept:trial.concept,file:trial.file,sha256:trial.sha256,split:trial.split,is_target:trial.is_target}:{}),...extra,event_code:code};this.events.push(row);
   this.host.collectionEvent(type,row,row.epoch_ms).then(ok=>{row.marker_written=ok;}).catch(e=>{row.marker_written=false;for(const e of this.events)if(e.trial_id>=row.trial_id&&e.attempt>=row.attempt)e.valid=false;this.error=e.message;this.pause('事件未确认写入');if(!this.finishing&&row.trial_id>0){this.index=Math.min(this.index,row.trial_id-1);this.status='paused';}});return row;},
  closePhase(){if(this.phaseRow&&this.phaseRow.actual_duration_ms==null)this.phaseRow.actual_duration_ms=performance.now()-this.phaseRow.actual_onset_ms;},
  openingRest(){
   const seconds=this.isImage?this.baselineSeconds:this.design.text_config.timing_seconds.opening_rest;
   this.phase=this.isImage?'baseline':'opening_rest';this.draw();
   this.phaseRow=this.emit(this.isImage?'BASELINE_ONSET':'opening_rest_onset',{planned_duration_s:seconds,exclude_from_training:true},
    this.isImage?0:this.design.text_triggers.opening_rest_onset);
   this.clock.start(seconds);
  },
  startBlock(){
   this.initialBaseline=false;
   this.emit('BLOCK_START',{block:this.trial.block,block_type:this.trial.block_type},
    this.isImage?10:this.design.text_triggers['block_start_'+this.trial.block_type]);
   this.startTrial();
  },
  startTrial(){this.initialBaseline=false;this.attempt++;this.trialStart=this.events.length;this.phaseIndex=0;const t=this.trial;
   if(this.isImage)this.phases=[['image',t.stimulus_s,t.is_target?'TARGET_ONSET':'STIM_ONSET',t.is_target?2:1],['blank',t.blank_s,'STIM_OFFSET',0]];
   else{const m=this.design.text_triggers;this.phases=[['cue',t.cue_s,'cue_onset',m.cue[t.class_id]],['delay',t.delay_s,'delay_onset',m.delay_onset],[t.condition,t.task_s,t.condition+'_onset',m[t.condition][t.class_id]],['rest',t.rest_s,'rest_onset',m.rest_onset]];}
   this.enterPhase();
  },
  enterPhase(){this.closePhase();const [phase,seconds,event,code]=this.phases[this.phaseIndex];this.phase=phase;this.draw();this.phaseRow=this.emit(event,{planned_duration_s:seconds},code);this.clock.start(seconds);
   if(this.isImage&&phase==='image'&&this.trial.is_target)this.target={at:performance.now(),trial_id:this.trial.trial_id,block:this.trial.block,attempt:this.attempt,responded:false};
  },
  loop(){this.now=performance.now();if(this.target&&!this.target.responded&&this.now-this.target.at>1000){this.score.misses++;this.emit('TARGET_MISS',{target_trial_id:this.target.trial_id,valid:false},0);this.target=null;}
   if(this.running){if(!this.host.pyStreaming||!this.host.isRecording||!this.host.eegLastFrameAt||performance.now()-this.host.eegLastFrameAt>3000)this.pause('数据或录制中断');else if(this.host.collectionPending>30)this.pause('刺激事件确认积压');else{const due=this.clock.due(this.isImage?Math.max(50,3000/(this.refreshHz||60)):250);if(due==='late')this.pause('刺激呈现延迟超限');else if(due==='next')this.advance();}}
   this.frame=requestAnimationFrame(()=>this.loop());
  },
  advance(){this.closePhase();if(this.initialBaseline){this.emit(this.isImage?'BASELINE_OFFSET':'opening_rest_offset',{exclude_from_training:true});
    if(this.isImage)this.startBlock();
    else{this.initialBaseline=false;this.status='break';this.phase='idle';this.gateAt=performance.now();this.minBreak=0;this.draw();}return;}if(this.phase==='tail'){this.finish('completed');return;}
   this.phaseIndex++;if(this.phaseIndex<this.phases.length){this.enterPhase();return;}
   for(const row of this.events.slice(this.trialStart))if(row.marker_written!==false)row.valid=true;
   this.emit('TRIAL_END',{valid:true});const ended=this.trial;
   this.nextTrial(ended);
  },
  nextTrial(ended){
   const next=this.plan[this.index+1];
   if(next?.block!==ended.block)this.emit('BLOCK_END',{block:ended.block,block_type:ended.block_type},this.isImage?11:this.design.text_triggers.block_end);
   this.index++;
   if(!next){
    if(!this.isImage){this.finish('completed');return;}
    this.phase='tail';this.draw();this.phaseRow=this.emit('POST_STIMULUS_TAIL',{planned_duration_s:1.2});this.clock.start(1.2);return;
   }
   if(next.block!==ended.block){
    this.status='break';this.phase='rest';this.gateAt=performance.now();
    this.minBreak=this.isImage?(this.mode==='practice'?10:20):0;this.draw();return;
   }
   this.startTrial();
  },
  response(event=null){const now=performance.now();const stamp=Number(event?.timeStamp);const keyAt=event&&Number.isFinite(stamp)&&stamp>0&&stamp<=now+1000?stamp:now;const eligible=!this.initialBaseline&&['image','blank','tail'].includes(this.phase);const rt=this.target?keyAt-this.target.at:null;const correct=eligible&&!!this.target&&!this.target.responded&&rt>=0&&rt<=1000;if(correct){this.target.responded=true;this.score.hits++;}else if(eligible)this.score.falseAlarms++;this.emit('RESPONSE',{key:'space',key_code:event?.code||'Space',rt_ms:rt,correct,target_trial_id:this.target?.trial_id??null,response_context:eligible?'stimulus':'baseline',exclude_from_training:!eligible,actual_onset_ms:keyAt,epoch_ms:performance.timeOrigin+keyAt,keyboard_event_epoch_ms:performance.timeOrigin+keyAt,keyboard_processing_delay_ms:now-keyAt},3);},
  pause(reason){if(!this.running)return;this.closePhase();if(this.index<this.plan.length&&!this.initialBaseline)for(const row of this.events.slice(this.trialStart))if(row.attempt===this.attempt)row.valid=false;if(this.target?.trial_id===this.trial?.trial_id)this.target=null;this.status='paused';this.error=reason;this.emit('TRIAL_INTERRUPTED',{valid:false,reason,quality_flag:reason});this.phase='idle';this.draw();},
  async resume(){if(!['paused','break'].includes(this.status)||this.preparing||this.host.collectionPending||this.breakRemaining)return;if(!this.host.isRecording||!this.host.pyStreaming){this.error='录制已中断，请结束会话后开始新的采集';return;}
   if(this.mode==='formal'&&document.fullscreenElement!==this.$refs.stage){this.error='请重新进入全屏';return;}
   const wasBreak=this.status==='break';this.status='running';this.error='';
   if(wasBreak){this.startBlock();return;}
   this.emit('RESUME');
   if(this.initialBaseline)this.openingRest();
   else if(this.index>=this.plan.length){this.phase='tail';this.clock.start(1.2);}
   else this.startTrial();
  },
  async finish(status){if(this.finishing)return;this.finishing=true;if(status==='completed'&&this.mode==='practice')this.practiceApproved=!this.isImage||(this.score.hits+this.score.misses>0&&this.score.hits/(this.score.hits+this.score.misses)>=.8);this.target=null;this.status=status==='completed'?'done':'stopped';this.phase='idle';this.draw();this.emit(status==='completed'?'EXPERIMENT_END':'ABORT',{status,notes:this.notes},this.isImage?255:status==='completed'?this.design.text_triggers.experiment_end:0);try{await this.host.finishCollection(this.sessionTask,status,{score:this.score,mode:this.mode,notes:this.notes,completedTrials:this.events.filter(r=>r.type==='TRIAL_END'&&r.valid===true).length},this.events);}
   catch(e){this.error=e.message;}finally{this.finishing=false;}},
  stop(reason='人工结束'){if(!this.locked)return Promise.resolve();if(this.running)this.pause(reason);return this.finish('aborted');},
  draw(){const canvas=this.$refs.canvas;if(!canvas)return;const stage=this.$refs.stage;const width=Math.max(640,stage.clientWidth||960),height=Math.round(width*9/16);canvas.width=width;canvas.height=height;const c=canvas.getContext('2d');c.fillStyle=this.isImage?'#808080':'#535353';c.fillRect(0,0,width,height);c.fillStyle='#fff';c.textAlign='center';c.textBaseline='middle';c.font=`${Math.round(height*.1)}px "Microsoft YaHei",sans-serif`;
   if(this.isImage){if(this.phase==='image'&&this.trial){const image=this.images.get(this.trial.stimulus_id);if(image){const raw=2*Number(this.viewDistanceCm)*Math.tan(Number(this.imageAngle)*Math.PI/360)*(window.screen.width/Number(this.widthCm));const size=Math.min(raw,width*.8,height*.8);c.drawImage(image,(width-size)/2,(height-size)/2,size,size);}}if(this.phase!=='idle'){c.font=`${Math.round(height*.035)}px sans-serif`;c.fillText('+',width/2,height/2);}}
   else{const text=this.phase==='cue'?this.trial?.class_name_zh:this.phase==='imagery'?'●':this.phase==='soft_read'?'■':'';if(text)c.fillText(text,width/2,height/2);}
  },
 },
 template:`<section class="research-workspace"><div class="page-heading"><div><h2>{{title}}</h2></div><span class="source-badge" :class="{ok:host.pyStreaming}">{{host.pyStreaming?'EEG 已连接':'等待设备'}}</span></div>
 <div class="research-layout"><aside class="robot-settings"><fieldset :disabled="locked||preparing"><label>被试编号<input v-model="subject" placeholder="sub-001" /></label><div class="form-grid"><label>会话编号<input v-model="session" /></label><label>随机种子<input v-model.number="seed" type="number" /></label></div><label v-if="!isImage">采集任务<select v-model="selection"><option value="both">关键词＋意图</option><option value="keyword">仅关键词</option><option value="intent">仅意图</option></select></label><template v-else><label>正式睁眼基线 / 秒<input v-model.number="baselineSeconds" type="number" min="0" max="120" /></label><div class="form-grid"><label>屏幕宽度 / cm<input v-model.number="widthCm" type="number" /></label><label>观看距离 / cm<input v-model.number="viewDistanceCm" type="number" /></label></div></template></fieldset>
 <p class="robot-help">{{isImage?'正式：200 张测试图，每图每会话 20 次，100 ms 图片＋100 ms 空屏；每块 200 张普通图。四次会话累计每图 80 次。练习可单独进行，正式采集可直接开始。':'完整正式采集 195 次：7 个关键词＋8 个意图，每词 12 次想象，最后独立区块每词轻声朗读 1 次。'}} </p><details class="robot-guidance"><summary>受试者指导语</summary><p>{{isImage?'始终注视中央，自然观看图片，普通图片不按键；看到注意力目标时按空格。如不适，立即告知实验员。':'看到文字先记住，不要提前默念；圆点出现后只在心中自然说出一次，不发声、不动嘴。看到方块时轻声读出刚才的词一次。空屏时可以自然眨眼。'}}</p></details><div class="button-row"><button class="secondary-btn" :disabled="locked||preparing||!design" @click="start(true)">{{preparing?'准备资源中…':'练习并录制'}}</button><button class="primary-btn" :disabled="locked||preparing||!design" @click="start(false)">正式采集并录制</button></div></aside>
 <div><div class="card-head"><h3>被试画面</h3><button class="quiet-link" @click="full">全屏 ↗</button></div><div class="research-stage" ref="stage"><canvas ref="canvas" aria-label="实验刺激画面"></canvas><div v-if="!running" class="research-gate" :class="{'is-briefing':status==='briefing'}"><strong>{{gateTitle}}</strong><template v-if="status==='briefing'"><p v-if="isImage&&!pendingPractice&&baselineSeconds>0">首先进行 {{baselineSeconds}} 秒睁眼静息。请保持放松，注视灰色背景中央的白色十字；静息结束后自动呈现图片。</p><p>{{isImage?'图片出现时保持中央注视。看到红白靶心，按一次空格；普通图片不按键。':'先记住文字。圆点出现后在心里说一次，方块出现后轻声读一次。'}} </p><img v-if="isImage" class="research-target-example" src="./research-assets/stimuli/attention_target.png" alt="红白靶心" /><div class="button-row"><button class="secondary-btn" @click="status='idle'">返回</button><button class="primary-btn" :disabled="preparing" @click="start(pendingPractice,true)">{{preparing?'正在准备…':pendingPractice?'开始练习':'全屏并开始采集'}}</button></div></template><p v-if="!isImage&&!pendingPractice">开始后先安静坐好 60 秒，自然呼吸。</p><p v-if="status==='break'">{{isImage?'请休息 '+breakRemaining+' 秒，之后由实验员继续。':trial?.block_type==='soft_read'?'接下来是轻声朗读区块。由实验员确认信号后继续。':'由实验员确认信号后开始下一块。'}}</p><button v-if="['paused','break'].includes(status)" class="primary-btn" :disabled="breakRemaining>0||host.collectionPending>0" @click="resume">{{status==='paused'?'重做当前试次':'开始下一块'}}</button><template v-if="['idle','done','stopped'].includes(status)"><p>{{isImage?'RSVP 图片序列 · 注意力目标按空格':'提示文字与想象阶段分离'}}</p><button class="secondary-btn" :disabled="preparing||finishing||!design" @click="start(true)">开始练习并录制</button><button class="primary-btn" :disabled="preparing||finishing||!design" @click="start(false)">开始正式采集</button></template></div></div><div class="button-row"><button class="secondary-btn" :disabled="!running" @click="pause('实验员暂停')">暂停 · Esc</button><button class="ghost-btn" :disabled="!locked" @click="stop()">结束并保存</button><span>{{mode==='practice'?'练习':'正式'}} · {{initialBaseline?(isImage?'睁眼静息':'起始静息')+' · 剩余 '+Math.max(0,Math.ceil((clock.deadline-now)/1000))+' 秒':progress+' · '+({image:'图片呈现',blank:'注视间隔',tail:'结束等待',baseline:'注视准备',cue:'提示',delay:'等待',imagery:'想象',soft_read:'轻声读',rest:'休息',idle:'准备'})[phase]}}</span></div><p class="robot-help" v-if="isImage">目标命中 {{score.hits}} · 漏检 {{score.misses}} · 误报 {{score.falseAlarms}} · 刷新率 {{refreshHz.toFixed(1)}} Hz</p></div></div><label class="research-note">异常与备注<textarea v-model="notes" rows="2"></textarea></label><p v-if="error" class="mi-error" role="alert">{{error}}</p></section>`
};
