export const FINGERS = ['拇指','食指','中指','无名指','小指'];
export const PARADIGMS = {
 fingers: {title:'十指运动想象',blocks:4,repeats:10,practice:2,classes:['L','R'].flatMap((s)=>FINGERS.map((n,i)=>({key:s+(i+1),label:(s==='L'?'左手':'右手')+n,code:(s==='L'?11:21)+i})))},
 directions: {title:'四方向意图',blocks:2,repeats:20,practice:2,classes:[{key:'forward',label:'前进',code:31,arrow:'↑'},{key:'backward',label:'后退',code:32,arrow:'↓'},{key:'left',label:'左转',code:33,arrow:'←'},{key:'right',label:'右转',code:34,arrow:'→'}]},
};
export function seededRandom(seed){let x=seed>>>0;return()=>{x=(x+0x6D2B79F5)>>>0;let t=x;t=Math.imul(t^(t>>>15),t|1);t^=t+Math.imul(t^(t>>>7),t|61);return((t^(t>>>14))>>>0)/4294967296;};}
export function balancedOrder(classes,repeats,random){
 for(let attempt=0;attempt<1000;attempt++){
  const left=classes.map(()=>repeats),out=[];
  while(out.length<classes.length*repeats){
   const choices=classes.map((_,i)=>i).filter(i=>left[i]&&!(out.length>1&&out.at(-1).key===classes[i].key&&out.at(-2).key===classes[i].key));
   if(!choices.length)break;
   let pick=random()*choices.reduce((n,i)=>n+left[i],0);const i=choices.find(i=>(pick-=left[i])<0)??choices.at(-1);
   left[i]--;out.push(classes[i]);
  }
  if(out.length===classes.length*repeats)return out;
 }
 throw Error('无法生成平衡试次');
}
// Tick is driven by requestAnimationFrame. The event timestamp describes the software
// presentation boundary, not a hardware trigger or a measured display photon onset.
export class RobotSession {
 constructor({kind,subject,session,seed,emit=()=>{},now=()=>performance.now(),epoch=()=>Date.now()}){
  this.kind=kind;this.config=PARADIGMS[kind];this.subject=subject;this.session=session;this.seed=seed;this.random=seededRandom(seed);this.emit=emit;this.now=now;this.epoch=epoch;
  this.events=[];this.status='ready';this.mode='practice';this.block=0;this.trial=0;this.attempt=0;this.phase='idle';this.t0=now();this.order=[];this.completed=0;this.item=null;
 }
 log(type,extra={}){const row={version:'robot-paradigms-2',id:`robot-${this.t0}-${this.events.length}`,subject_id:this.subject,session_id:this.session,paradigm:this.kind,seed:this.seed,mode:this.mode,run_id:this.mode==='practice'?0:this.block+1,trial_id:Math.min(this.trial+1,this.order.length||1),attempt:this.attempt,type,label:this.item?.key||'',event_code:this.item?.code||'',phase:this.phase,planned_onset_ms:this.planned??this.now(),actual_onset_ms:this.now(),elapsed_ms:this.now()-this.t0,epoch_ms:this.epoch(),valid:null,marker_written:null,...extra};this.events.push(row);this.emit(row);return row;}
 begin(formal=false,startBlock=0){if(formal){this.mode='formal';this.block=Math.max(0,Math.min(this.config.blocks-1,startBlock));this.trial=0;this.order=balancedOrder(this.config.classes,this.config.repeats,this.random);this.log('session_start',{start_block:this.block+1});this.log('formal_start',{practice_skipped:true,start_block:this.block+1});this.status='running';this.log('block_start');if(this.kind==='directions'&&this.block===0){this.item=null;this.phase='baseline';this.duration=10;this.planned=this.now();this.deadline=this.now()+10000;this.phaseRow=this.log('baseline_onset',{planned_duration_s:10});}else this.startTrial();return;}this.log('session_start');this.order=balancedOrder(this.config.classes,this.config.practice,this.random);this.status='running';this.log('block_start');this.startTrial();}
 startTrial(){this.attempt++;this.item=this.order[this.trial];this.iti=1.5+this.random();this.trialStart=this.events.length;this.phases=this.kind==='fingers'?[['prep',1],['cue',3],['iti',this.iti]]:[['cue',2],['imagery',5],['rest',3]];this.phaseIndex=0;this.enter();}
 closePhase(){if(this.phaseRow&&this.phaseRow.actual_duration_ms==null)this.phaseRow.actual_duration_ms=this.now()-this.phaseRow.actual_onset_ms;}
 enter(planned=this.now()){
  this.closePhase();
  this.planned=planned;const [phase,duration]=this.phases[this.phaseIndex];this.phase=phase;this.duration=duration;this.deadline=this.now()+duration*1000;
  this.phaseRow=this.log(phase+'_onset',{planned_duration_s:duration,...(['iti','rest'].includes(phase)?{rest_instruction:'eyes_open_center_fixation'}:{}),iti_s:this.kind==='fingers'?this.iti:'',event_code:phase==='cue'?this.item.code:''});
 }
 tick(){if(this.status!=='running'||this.now()<this.deadline)return;if(this.now()-this.deadline>250){this.pause('呈现延迟超过 250 ms');return;}
  this.closePhase();const deadline=this.deadline;
  if(this.phase==='baseline'){this.startTrial();return;}
  this.phaseIndex++;
  if(this.phaseIndex<this.phases.length){this.enter(deadline);return;}
  for(const r of this.events.slice(this.trialStart))r.valid=true;
  this.log('trial_end',{valid:true,actual_trial_duration_ms:this.now()-this.events[this.trialStart].actual_onset_ms});this.completed++;this.trial++;
  if(this.trial<this.order.length){this.startTrial();return;}
  this.log('block_end',{trial_id:this.order.length});this.phase='idle';this.item=null;
  if(this.mode==='practice'){this.status='practice_done';return;}
  if(this.block+1===this.config.blocks){this.status='done';this.log('session_end');return;}
  this.status='break';this.log('break_start');
 }
 next(){if(this.status==='practice_done'){this.mode='formal';this.block=0;this.trial=0;this.order=balancedOrder(this.config.classes,this.config.repeats,this.random);this.log('formal_start');}
  else if(this.status==='break'){this.log('break_end');this.block++;this.trial=0;this.order=balancedOrder(this.config.classes,this.config.repeats,this.random);}
  else return;
  this.status='running';this.log('block_start');
  if(this.kind==='directions'&&this.block===0){this.item=null;this.phase='baseline';this.duration=10;this.planned=this.now();this.deadline=this.now()+10000;this.phaseRow=this.log('baseline_onset',{planned_duration_s:10});}else this.startTrial();
 }
 invalidateAttempt(row){for(const r of this.events)if(r.mode===row.mode&&r.run_id===row.run_id&&r.trial_id===row.trial_id&&r.attempt===row.attempt)r.valid=false;}
 rewind(row){
  if(this.status==='stopped')return;
  if(row.mode!==this.mode||row.run_id!==(this.mode==='practice'?0:this.block+1))return;
  if(row.trial_id<=this.trial+1){
   for(const e of this.events)if(e.mode===row.mode&&e.run_id===row.run_id&&e.trial_id>=row.trial_id)e.valid=false;
   this.trial=Math.max(0,row.trial_id-1);this.item=this.order[this.trial];
   if(this.status!=='running'){this.status='running';this.phase='idle';}
   if(row.type==='baseline_onset')this.phase='baseline';
   this.pause('事件写入异常，重做未确认试次');
  }
 }
 pause(reason){if(this.status!=='running')return;this.closePhase();this.invalidateAttempt({mode:this.mode,run_id:this.mode==='practice'?0:this.block+1,trial_id:Math.min(this.trial+1,this.order.length||1),attempt:this.attempt});this.status='paused';this.reason=reason;this.log('trial_interrupted',{valid:false,quality_flag:reason,reason});this.resumeBaseline=this.phase==='baseline';this.phase='idle';}
 resume(){if(this.status!=='paused')return;this.status='running';this.log('resume');if(this.resumeBaseline){this.phase='baseline';this.duration=10;this.planned=this.now();this.deadline=this.now()+10000;this.phaseRow=this.log('baseline_onset',{planned_duration_s:10});}else this.startTrial();}
 stop(){if(['done','stopped'].includes(this.status))return;this.pause('人工结束');this.status='stopped';this.log('session_aborted',{valid:false});this.phase='idle';this.item=null;}
}
export function eventCsv(events){const fields=[...new Set(events.flatMap(r=>Object.keys(r)))];return '\uFEFF'+[fields,...events.map(r=>fields.map(k=>r[k]??''))].map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n');}
