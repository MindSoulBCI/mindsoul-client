import {seededRandom} from './robot-paradigm-engine.js';
export function hashSeed(subject,session,seed){let x=2166136261;for(const ch of `${subject}|${session}|${seed}`){x=Math.imul(x^ch.codePointAt(0),16777619)>>>0;}return x;}
function shuffle(items,random){const out=items.slice();for(let i=out.length-1;i>0;i--){const j=Math.floor(random()*(i+1));[out[i],out[j]]=[out[j],out[i]];}return out;}
function constrained(items,random){
 for(let attempt=0;attempt<10000;attempt++){
  const order=shuffle(items,random);
  if(order.every((item,i)=>i<2||item.class_id!==order[i-1].class_id||item.class_id!==order[i-2].class_id))return order;
 }
 throw Error('无法生成受约束随机顺序');
}
export function textSchedule(design,subject,session,seed,practice=false,selection='both'){
 const suffix=subject.match(/(\d+)$/);
 if(!suffix)throw Error('被试编号末尾需包含数字，用于平衡任务顺序');
 const random=seededRandom(hashSeed(subject,session,seed));
 const order=Number(suffix[1])%2?['keyword','intent']:['intent','keyword'];
 const config=design.text_config,timing=config.timing_seconds;
 const blocks=[],seen=new Map();
 for(const task of order.filter(task=>selection==='both'||selection===task)){
  const classes=design.text_classes[task];
  const blockCount=practice?1:config.blocks_per_task;
  const repetitions=practice?1:config.imagery_repetitions_per_class/blockCount;
  for(let block=0;block<blockCount;block++){
   const pool=classes.flatMap(item=>Array.from({length:repetitions},()=>item));
   if(practice&&selection!=='both')while(pool.length<9)pool.push(classes[pool.length%classes.length]);
   const items=constrained(pool,random);
   for(const item of items)if(!seen.has(item.class_id))seen.set(item.class_id,item);
   blocks.push({key:task,within: block+1,items});
  }
 }
 const readRepetitions=practice?1:config.soft_read_repetitions_per_active_class;
 const spoken=practice?[seen.values().next().value]:[...seen.values()];
 if(readRepetitions&&seen.size)blocks.push({key:'soft_read',within:practice?2:config.blocks_per_task+1,
  items:Array.from({length:readRepetitions},()=>spoken).flat()});
 let trial=0;
 return blocks.flatMap((block,index)=>{
  const read=block.key==='soft_read';
  const min=read?timing.soft_read_rest_min:timing.rest_min;
  const max=read?timing.soft_read_rest_max:timing.rest_max;
  return block.items.map((item,i)=>({...item,stimulus_text:item.class_name_zh,condition:read?'soft_read':'imagery',
   block_type:block.key,block:index+1,block_within_task:block.within,trial_id:++trial,trial_within_block:i+1,
   is_practice:practice,cue_s:timing.cue,delay_s:timing.delay,task_s:read?timing.soft_read:timing.imagery,
   rest_s:min+random()*(max-min)}));
 });
}
export function imageSchedule(design,subject,session,seed,practice=false){
 const random=seededRandom(hashSeed(subject,session,seed)),normal=design.image_manifest.filter(s=>!s.is_target),targets=design.image_manifest.filter(s=>s.is_target);if(!normal.length||!targets.length)throw Error('缺少普通图片或注意力目标');
 let pool=normal.flatMap(s=>Array.from({length:practice?1:s.repetitions},()=>s));
 for(let a=0;a<500;a++){const candidate=shuffle(pool,random);pool=candidate;if(pool.every((x,i)=>!i||x.concept!==pool[i-1].concept))break;}
 if(practice)pool=pool.slice(0,40);
 const cfg=practice?design.image_pilot_config:design.image_config,expanded=[];let remain=Math.floor(cfg.target_interval_min+random()*(cfg.target_interval_max-cfg.target_interval_min+1));
 for(const s of pool){expanded.push(s);if(--remain===0){expanded.push(targets[Math.floor(random()*targets.length)]);remain=Math.floor(cfg.target_interval_min+random()*(cfg.target_interval_max-cfg.target_interval_min+1));}}
 let block=1,count=0;return expanded.map((t,i)=>{if(!t.is_target&&count===cfg.trials_per_block){block++;count=0;}if(!t.is_target)count++;return {...t,block,trial_id:i+1,is_practice:practice,stimulus_s:cfg.stimulus_seconds,blank_s:cfg.blank_seconds};});
}
export class PresentationClock{
 constructor(now=()=>performance.now()){this.now=now;this.active=false;}
 start(duration){this.onset=this.now();this.deadline=this.onset+duration*1000;this.active=true;}
 due(maxDelayMs){if(!this.active||this.now()<this.deadline)return 'wait';return this.now()-this.deadline>maxDelayMs?'late':'next';}
}
