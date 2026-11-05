import {beforeAll,describe,it,expect,vi} from 'vitest';
import {huirenDefaults,HUIREN_LABELS,huirenMixin} from './huiren-device.js';
import {synchronizeDeviceConfiguration,DEVICE_PROFILE_CHOICES} from './app-state.js';
import {contactMapNodes} from './contact-quality.js';
let app;
beforeAll(async()=>{globalThis.Vue={createApp(value){app=value;return{mount(){}};}};await import('./app.js');});
describe('three device isolation',()=>{
 it('exposes all three physical IDs and uses the Huiren hardware montage',()=>{
  expect(DEVICE_PROFILE_CHOICES.map(p=>p.id)).toContain('huiren_eegpro32');expect(HUIREN_LABELS.split(',')).toHaveLength(32);
  const nodes=contactMapNodes([{channel:'A1'},{channel:'PO3'},{channel:'FC1'}],'huiren_eegpro32');
  expect(nodes.map(n=>n.channel)).toEqual(['A1','PO3','FC1']);expect(nodes[0].x).not.toBe(nodes[1].x);
 });
 it('hydrates only Huiren settings without touching either other vendor',()=>{
  const bor={tcpPort:5001},pony={host:'127.0.0.1',port:8712};const state={huirenSettings:huirenDefaults(),boruienSettings:bor,neuracleSettings:pony};
  synchronizeDeviceConfiguration(state,{deviceProfileId:'huiren_eegpro32',deviceConfig:{serialPort:'COM9',channelLabels:['C3','C4']}});
  expect(state.huirenSettings.serialPort).toBe('COM9');expect(state.boruienSettings).toBe(bor);expect(state.neuracleSettings).toBe(pony);
 });
 it('configuration payload uses the chosen vendor form',()=>{
  const state={selectedEegProfileId:'huiren_eegpro32',huirenSettings:{...huirenDefaults(),serialPort:'COM9'},boruienSettings:{tcpPort:5001},neuracleSettings:{host:'x'}};
  const p=app.methods.deviceConfigPayload.call(state);expect(p.serialPort).toBe('COM9');expect(p.channelLabels).toHaveLength(32);expect(p.host).toBeUndefined();expect(p.tcpPort).toBeUndefined();
 });
 it('firmware switch clears only Huiren optional commands',()=>{
  const s={huirenSettings:{...huirenDefaults(),gainCommand:'sg{gain}',rateCommand:'ssr{code}',impedanceOff:'test-only'},neuracleSettings:{port:8712},onEegProfileChanged:vi.fn()};
  huirenMixin.methods.huirenFirmwareChanged.call(s);expect(s.huirenSettings.impedanceOff).toBe('');expect(s.neuracleSettings.port).toBe(8712);
 });
 it('does not apply Boruien three-reading gate to Huiren',()=>{
  const s={pyDeviceProfileId:'huiren_eegpro32',impedanceRequired:true,impedanceSummary:{passed:true},contactPolicyApplied:false};
  expect(app.computed.impedancePassed.call(s)).toBe(true);s.huirenBusy=true;expect(app.computed.impedancePassed.call(s)).toBe(false);
 });
 it('exports Huiren resistance with its own units, source and filename',async()=>{
  const invoke=vi.fn().mockResolvedValue({path:'Downloads/BCI'});const s={isHuiren:true,impedanceUpdatedAt:1000,impedanceChannels:[{channel:'Fp1',required:true,level:'good',value:100,unit:'kΩ',measuredAt:500}],impedanceLevelLabel:()=> '好',tauriGlobal:{core:{invoke}}};
  await app.methods.exportContactSnapshot.call(s);const file=invoke.mock.calls[0][1].files[0];expect(file.name).toContain('Huiren');expect(file.contents).toContain('阻抗kOhm');expect(file.contents).toContain('HUIREN_LEADOFF_KOHM');expect(file.contents).not.toContain('BORUIEN_SDK');
 });
});

describe('Huiren resilient scan',()=>{
 function scanner(reply){
  return {huirenCanMeasure:true,huirenBusy:false,huirenCancel:false,huirenDisposed:false,connectionEpoch:0,pyConnected:true,huirenChannel:19,
   huirenMappedChannels:Array.from({length:32},(_,i)=>({channel:i+1,position:'CH'+(i+1)})),huirenScanResults:[],huirenProgress:'',huirenMessage:'',requestProtocol:vi.fn(reply)};
 }
 it('retries a transient failure and reaches CH32 without stopping at CH02',async()=>{
  const seen=[];let failed=false;
  const s=scanner(async(_target,_path,p)=>{seen.push(p.channel);if(p.channel===2&&!failed){failed=true;return {kind:'error',payload:{retryable:true,message:'window timeout'}};}return {kind:'response',path:'/bci/device/impedance',payload:{}};});
  await huirenMixin.methods.huirenMeasure.call(s,true);
  expect(seen).toHaveLength(33);expect(seen.slice(0,4)).toEqual([1,2,2,3]);expect(seen.at(-1)).toBe(32);
  expect(s.huirenScanResults).toHaveLength(32);expect(s.huirenBusy).toBe(false);expect(s.huirenProgress).toContain('成功 32');
 });
 it('retains a failed channel and continues after two recoverable failures',async()=>{
  const s=scanner(async(_target,_path,p)=>p.channel===2?{kind:'error',payload:{retryable:true,message:'valid frame timeout'}}:{kind:'response',path:'/bci/device/impedance',payload:{}});
  await huirenMixin.methods.huirenMeasure.call(s,true);
  expect(s.requestProtocol).toHaveBeenCalledTimes(33);expect(s.huirenScanResults[1].success).toBe(false);
  expect(s.huirenMessage).toContain('CH02');expect(s.huirenProgress).toContain('成功 31');expect(s.huirenScanResults.at(-1).channel).toBe(32);
 });
 it('aborts on disconnected reader or failed hardware restoration',async()=>{
  const s=scanner(async()=>({kind:'error',payload:{retryable:false,message:'restore failed'}}));
  await huirenMixin.methods.huirenMeasure.call(s,true);
  expect(s.requestProtocol).toHaveBeenCalledTimes(1);expect(s.huirenMessage).toContain('中止于 CH01');expect(s.huirenBusy).toBe(false);
 });
 it('does not retry a lost response when operation completion is unknown',async()=>{
  const s=scanner(async()=>null);await huirenMixin.methods.huirenMeasure.call(s,true);
  expect(s.requestProtocol).toHaveBeenCalledTimes(1);expect(s.huirenMessage).toContain('重新连接');
 });
 it('does not request the next channel after cancellation',async()=>{
  const s=scanner(async()=>{s.huirenCancel=true;return {kind:'response',path:'/bci/device/impedance',payload:{}};});
  await huirenMixin.methods.huirenMeasure.call(s,true);expect(s.requestProtocol).toHaveBeenCalledTimes(1);expect(s.huirenMessage).toBe('检测已停止');
 });
 it('single-channel retry targets actual hardware CH19',async()=>{
  const s=scanner(async()=>({kind:'response',path:'/bci/device/impedance',payload:{}}));await huirenMixin.methods.huirenMeasure.call(s,false);
  expect(s.requestProtocol.mock.calls[0][2].channel).toBe(19);expect(s.huirenProgress).toContain('成功 1');
 });
});

describe('explicit Huiren montage',()=>{
 it('starts with unconnected locations instead of guessing CH01=Fp1',()=>{
  const config=huirenDefaults();expect(config.channelMap).toEqual(Array(32).fill(null));expect(config.channelLabels.split(',')[18]).toBe('CH19');expect(config.rateControl).toBe('set');expect(config.samplingRate).toBe(1000);
 });
 it('binds Fp2 to hardware CH19 and leaves Fp1 disconnected',()=>{
  const s={huirenDraftMap:Array(32).fill(null),huirenSelectedPosition:'Fp2',huirenBinding:19,pyConnected:false,deviceConfigLocked:false,huirenMapError:''};
  huirenMixin.methods.huirenDraftBind.call(s);expect(s.huirenDraftMap[18]).toBe('Fp2');expect(s.huirenDraftMap.includes('Fp1')).toBe(false);
  s.huirenBinding=0;huirenMixin.methods.huirenDraftBind.call(s);expect(s.huirenDraftMap[18]).toBe(null);
 });
 it('does not steal another position binding or change a connected device mapping',()=>{
  const s={huirenDraftMap:Array(32).fill(null),huirenSelectedPosition:'Fp2',huirenBinding:19,pyConnected:false,deviceConfigLocked:false,huirenMapError:''};s.huirenDraftMap[18]='Oz';
  huirenMixin.methods.huirenDraftBind.call(s);expect(s.huirenDraftMap[18]).toBe('Oz');expect(s.huirenMapError).toBeTruthy();s.pyConnected=true;s.huirenBinding=1;huirenMixin.methods.huirenDraftBind.call(s);expect(s.huirenDraftMap[0]).toBe(null);
 });
 it('scans actual bound hardware channels only',async()=>{
  const calls=[];const s={huirenCanMeasure:true,huirenMappedChannels:[{channel:19,position:'Fp2'},{channel:7,position:'Oz'}],huirenCancel:false,huirenDisposed:false,pyConnected:true,connectionEpoch:0,
   requestProtocol:async(_t,_p,p)=>{calls.push(p.channel);return {kind:'response',path:'/bci/device/impedance',payload:{}};}};
  await huirenMixin.methods.huirenMeasure.call(s,true);expect(calls).toEqual([19,7]);expect(s.huirenProgress).toContain('2/2');
 });
});

it('exports Huiren mapping through native Windows file export',async()=>{
 const settings=huirenDefaults();settings.channelMap[18]='Fp2';const invoke=vi.fn().mockResolvedValue({path:'Downloads/BCI/exports/test'});
 const s={huirenSettings:settings,hasBridge:true,tauriGlobal:{core:{invoke}}};await huirenMixin.methods.huirenExportMapping.call(s);
 const payload=invoke.mock.calls[0][1];expect(invoke.mock.calls[0][0]).toBe('export_eeg_files');expect(JSON.parse(payload.files[0].contents).channelMap[18]).toBe('Fp2');expect(s.deviceConfigMessage).toContain('已导出');
});

it('restores only Huiren USB settings and preserves the physical mapping and COM selection',()=>{
 const saved=globalThis.localStorage;globalThis.localStorage={setItem:vi.fn()};
 try {
  const d=huirenDefaults();d.channelMap[18]='Fp2';
  const bor={tcpPort:5001},pony={host:'127.0.0.1'};
  const s={huirenSettings:{...d,serialPort:'COM5',samplingRate:250,serialDtr:true},boruienSettings:bor,neuracleSettings:pony,onEegProfileChanged:vi.fn()};
  huirenMixin.methods.huirenUsbPreset.call(s);
  expect(s.huirenSettings).toMatchObject({serialPort:'COM5',firmware:'eegpro_sum',baudRate:2000000,samplingRate:1000,rateControl:'set',serialDtr:false,serialRts:false});
  expect(s.huirenSettings.channelMap[18]).toBe('Fp2');expect(s.boruienSettings).toBe(bor);expect(s.neuracleSettings).toBe(pony);
 } finally {globalThis.localStorage=saved;}
});

it('uses the verified USB profile even when older saved firmware settings remain',()=>{
 const h={...huirenDefaults(),serialPort:'COM5',samplingRate:250,gain:1,serialDtr:true,firmware:'vendor_crc'};h.channelMap[18]='Fp2';
 const bor={tcpPort:5001},pony={host:'127.0.0.1'};
 const s={selectedEegProfileId:'huiren_eegpro32',huirenSettings:h,boruienSettings:bor,neuracleSettings:pony};
 const p=app.methods.deviceConfigPayload.call(s);
 expect(p).toMatchObject({serialPort:'COM5',samplingRate:1000,gain:24,serialDtr:false,serialRts:false,firmware:'eegpro_sum',rateControl:'set',baudRate:2000000});
 expect(p.channelMap[18]).toBe('Fp2');expect(s.boruienSettings).toBe(bor);expect(s.neuracleSettings).toBe(pony);
});
