import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {textSchedule,imageSchedule,hashSeed,PresentationClock} from './research-design.js';
const d=JSON.parse(readFileSync(new URL('./research-assets/design.json',import.meta.url)));
test('uploaded Chinese design has 180 imagery trials and 15 readings in a final independent block',()=>{
 for(let seed=0;seed<30;seed++){
  const plan=textSchedule(d,'sub-001','ses-01',seed);
  assert.equal(plan.length,195);
  assert.deepEqual([1,2,3,4,5].map(b=>plan.filter(t=>t.block===b).length),[42,42,48,48,15]);
  const imagery=plan.slice(0,180),read=plan.slice(180);
  assert.ok(imagery.every(t=>t.condition==='imagery'));
  assert.ok(read.every(t=>t.condition==='soft_read'&&t.block_type==='soft_read'));
  assert.deepEqual(read.map(t=>t.class_id),[...new Set(imagery.map(t=>t.class_id))]);
  for(const classes of Object.values(d.text_classes))for(const c of classes){
   assert.equal(imagery.filter(t=>t.class_id===c.class_id).length,12);
   assert.equal(read.filter(t=>t.class_id===c.class_id).length,1);
   assert.ok(d.text_triggers.cue[c.class_id]&&d.text_triggers.imagery[c.class_id]&&d.text_triggers.soft_read[c.class_id]);
  }
  for(let i=2;i<imagery.length;i++)if(imagery[i].block===imagery[i-2].block)
   assert.ok(!(imagery[i].class_id===imagery[i-1].class_id&&imagery[i].class_id===imagery[i-2].class_id));
  assert.ok(plan.every(t=>t.task_s===2.5&&t.cue_s===.8&&t.delay_s===.5&&t.baseline_s===undefined));
  assert.ok(imagery.every(t=>t.rest_s>=1.2&&t.rest_s<=1.8));
  assert.ok(read.every(t=>t.rest_s>=2&&t.rest_s<=2.5));
  assert.equal(d.text_config.timing_seconds.opening_rest,60);
 }
});
test('task order is counterbalanced and seeds are reproducible across days',()=>{assert.equal(textSchedule(d,'sub-002','ses-01',17)[0].task,'intent');const a=textSchedule(d,'sub-001','ses-01',17);assert.deepEqual(a,textSchedule(d,'sub-001','ses-01',17));assert.notEqual(hashSeed('sub-001','ses-01',17),hashSeed('sub-001','ses-02',17));assert.throws(()=>textSchedule(d,'invalid','ses-01',1));});
test('practice stays separate and teaches both pure imagery and soft read',()=>{const p=textSchedule(d,'sub-001','ses-01',1,true);assert.ok(p.length>=10&&p.length<=20);assert.ok(p.every(t=>t.is_practice));assert.ok(p.some(t=>t.condition==='soft_read'));assert.equal(textSchedule(d,'sub-001','ses-01',1,true,'keyword').length,10);});
test('RSVP has 4000 ordinary presentations: 20 per supplied image, 20 balanced blocks',()=>{const p=imageSchedule(d,'sub-001','ses-01',17);const ordinary=p.filter(t=>!t.is_target);assert.equal(ordinary.length,4000);assert.equal(new Set(ordinary.map(t=>t.stimulus_id)).size,200);assert.equal(new Set(p.map(t=>t.block)).size,20);for(const stimulus of d.image_manifest.filter(t=>!t.is_target))assert.equal(ordinary.filter(t=>t.stimulus_id===stimulus.stimulus_id).length,20);for(let b=1;b<=20;b++)assert.equal(ordinary.filter(t=>t.block===b).length,200);assert.ok(p.every(t=>t.stimulus_s===.1&&t.blank_s===.1));assert.deepEqual(p,imageSchedule(d,'sub-001','ses-01',17));let since=0;for(const t of p){if(t.is_target){assert.ok(since>=60&&since<=100);since=0;}else since++;}});
test('pilot has 40 ordinary images and all original stimulus hashes match',()=>{const p=imageSchedule(d,'sub-001','ses-01',17,true);assert.equal(p.filter(t=>!t.is_target).length,40);assert.ok(p.every(t=>t.is_practice&&t.stimulus_s===.5&&t.blank_s===.7));for(const row of d.image_manifest){const bytes=readFileSync(new URL('./research-assets/'+row.file,import.meta.url));assert.equal(createHash('sha256').update(bytes).digest('hex'),row.sha256);}});
test('presentation clock flags delayed frames without compressing phase times',()=>{let now=0;const clock=new PresentationClock(()=>now);clock.start(.1);now=90;assert.equal(clock.due(50),'wait');now=100;assert.equal(clock.due(50),'next');now=151;assert.equal(clock.due(50),'late');});
test('text presentation marks the opening rest and all five blocks, with no imagined labels on rest',async()=>{
 const {ResearchCollection:component}=await import('./research-collection.js');
 const finished=[];
 const session={...component.data(),design:d,isImage:false,mode:'formal',status:'running',
  initialBaseline:true,draw(){},clock:new PresentationClock(),host:{collectionEvent:async()=>true,finishCollection:async(...args)=>finished.push(args)}};
 Object.defineProperties(session,{
  trial:{get(){return session.plan[session.index];}},
  $refs:{value:{stage:{}}},
 });
 session.plan=textSchedule(d,session.subject,session.session,session.seed);
 for(const [key,method] of Object.entries(component.methods))if(key!=='draw')session[key]=method.bind(session);
 session.openingRest();
 assert.equal(session.phase,'opening_rest');
 assert.equal(session.events[0].event_code,4);
 assert.equal(session.events[0].class_id,undefined);
 session.advance();
 assert.equal(session.status,'break');
 for(let block=1;block<=5;block++){
  session.status='running';session.startBlock();
  while(session.status==='running')session.advance();
 }
 await Promise.resolve();
 assert.equal(session.status,'done');
 assert.equal(finished.length,1);
 assert.deepEqual(session.events.filter(e=>e.type==='BLOCK_START').map(e=>e.event_code),[242,242,243,243,245]);
 assert.equal(session.events.filter(e=>e.type==='BLOCK_END').length,5);
 assert.equal(session.events.filter(e=>e.type==='imagery_onset').length,180);
 assert.equal(session.events.filter(e=>e.type==='soft_read_onset').length,15);
});
