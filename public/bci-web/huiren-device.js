import {HUIREN} from './contact-quality.js';
import {applyPyProtocolMessage} from './app-state.js';
export const HUIREN_ID='huiren_eegpro32';
export const HUIREN_LABELS='Fp1,Fp2,F7,F3,Fz,F4,F8,FC5,FC1,FC2,FC6,T7,C3,Cz,C4,T8,CP5,CP1,CP2,CP6,P7,P3,Pz,P4,P8,PO3,PO4,O1,Oz,O2,A1,A2';
export const HUIREN_POSITIONS=Object.keys(HUIREN).map(p=>({FP1:'Fp1',FP2:'Fp2',FPZ:'Fpz',AFZ:'AFz',FZ:'Fz',FCZ:'FCz',CZ:'Cz',CPZ:'CPz',PZ:'Pz',POZ:'POz',OZ:'Oz'}[p]||p));
export function huirenLabels(mapping){return mapping.map((p,i)=>p||`CH${String(i+1).padStart(2,'0')}`).join(',');}
export function validateHuirenMap(mapping){
 if(!Array.isArray(mapping)||mapping.length!==32)throw Error('映射必须包含32个硬件CH');
 const used=mapping.filter(Boolean);
 if(used.some(p=>!HUIREN_POSITIONS.includes(p))||new Set(used).size!==used.length)throw Error('位置无效或重复绑定');
 return mapping.slice();
}
export function huirenDefaults(){const channelMap=Array(32).fill(null);return {serialPort:'',baudRate:2000000,firmware:'eegpro_sum',samplingRate:1000,gain:24,channelCount:32,channelMap,channelLabels:huirenLabels(channelMap),rateControl:'set',startMode:'auto',crcByteOrder:'auto',gainCommand:'',rateCommand:'',impedanceOff:'',serialDtr:false,serialRts:false};}
function savedSettings(){try{const saved=JSON.parse(localStorage.getItem('bci.huiren.settings')||'{}');const d={...huirenDefaults(),serialPort:saved.serialPort||'',channelMap:saved.channelMap};
 if(!Array.isArray(saved.channelMap)){d.channelMap=Array(32).fill(null);d.rateControl='set';if(d.firmware==='eegpro_sum')d.samplingRate=1000;}
 d.channelMap=validateHuirenMap(d.channelMap);d.channelLabels=huirenLabels(d.channelMap);return d;
}catch{return huirenDefaults();}}
export const huirenMixin={
 data(){return{huirenHealth:null,huirenHealthTimer:null,huirenHealthBusy:false,huirenHealthExport:'',huirenSettings:savedSettings(),huirenPorts:[],huirenPortsBusy:false,huirenBusy:false,huirenCancel:false,huirenDisposed:false,huirenSubjectReady:false,huirenChannel:1,huirenStatus:null,huirenMessage:'',huirenScanResults:[],huirenProgress:'',huirenMappingOpen:false,huirenDraftMap:Array(32).fill(null),huirenSelectedPosition:'Fp2',huirenBinding:0,huirenMapError:''};},
 computed:{isHuiren(){return this.selectedEegProfileId===HUIREN_ID;},huirenCanMeasure(){return this.isHuiren&&this.pyConnected&&this.pyCapabilities.impedance&&this.huirenSubjectReady&&!this.contactCollectionActive&&!this.huirenBusy&&this.huirenMappedChannels.length>0;},
  huirenMappedChannels(){return (this.huirenSettings.channelMap||[]).map((position,i)=>({position,channel:i+1})).filter(c=>c.position);},
  huirenMapNodes(){return HUIREN_POSITIONS.map(position=>({position,x:HUIREN[position.toUpperCase()][0],y:HUIREN[position.toUpperCase()][1],channel:this.huirenDraftMap.indexOf(position)+1}));},
  huirenSelectedHardware(){return (this.huirenSettings.channelMap||[]).indexOf(this.huirenSelectedPosition)+1;}
 },
 beforeUnmount(){clearInterval(this.huirenHealthTimer);this.huirenDisposed=true;this.huirenStop();},
 mounted(){this.huirenHealthTimer=setInterval(()=>this.huirenReadHealth(false),2000);},
 methods:{
  async huirenReadHealth(includeHistory=false){if(!this.isHuiren||!this.pyConnected||!this.hasBridge||this.huirenHealthBusy)return;this.huirenHealthBusy=true;try{const r=await this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py','/bci/device/acquisition-health',{includeHistory})});if(r.kind==='error')throw Error(r.payload?.message);const data=r.payload;if(includeHistory)return data;this.huirenHealth={...data,history:undefined,events:undefined,rawTailUv:undefined};}catch(e){this.huirenHealthExport=this.formatError(e);}finally{this.huirenHealthBusy=false;}},
  async huirenExportHealth(){try{const data=await this.huirenReadHealth(true);if(!data)return;data.display={acquisitionGapCount:this.acquisitionGapCount,displaySkippedFrames:this.eegPacketLoss,band:this.eegDisplayFilter,notch:this.eegNotch,sensitivityUv:this.eegSensitivity,lastFrameAgeMs:performance.now()-this.eegLastFrameAt};const r=await this.tauriGlobal.core.invoke('export_eeg_files',{files:[{name:'Huiren-acquisition-monitor-'+Date.now()+'.json',contents:JSON.stringify(data,null,2)}]});this.huirenHealthExport='已导出：'+r.path;}catch(e){this.huirenHealthExport=this.formatError(e);}},
  huirenUsbPreset(){
   if(this.pyConnected||this.deviceConfigLocked)return;
   const {serialPort,channelMap}=this.huirenSettings;
   this.huirenSettings={...huirenDefaults(),serialPort,channelMap:[...channelMap],channelLabels:huirenLabels(channelMap),rateControl:'set'};
   localStorage.setItem('bci.huiren.settings',JSON.stringify(this.huirenSettings));this.onEegProfileChanged();
  },
  huirenFirmwareChanged(){this.huirenSettings.gainCommand='';this.huirenSettings.rateCommand='';this.huirenSettings.impedanceOff='';this.huirenSettings.samplingRate=this.huirenSettings.firmware==='eegpro_sum'?1000:250;this.huirenSettings.rateControl='keep';this.huirenSettings.gain=24;this.onEegProfileChanged();},
  huirenOpenMapping(position='Fp2'){
   if(this.huirenBusy)return;
   this.huirenDraftMap=[...(this.huirenSettings.channelMap||Array(32).fill(null))];
   this.huirenMapError='';this.huirenMappingOpen=true;this.huirenSelectPosition(position);this.$nextTick?.(()=>document.querySelector('.huiren-map-dialog button')?.focus());
  },
  huirenSelectPosition(position){this.huirenSelectedPosition=position;this.huirenBinding=this.huirenDraftMap.indexOf(position)+1;},
  huirenDraftBind(){
   if(this.pyConnected||this.deviceConfigLocked)return;
   const position=this.huirenSelectedPosition,channel=Number(this.huirenBinding);
   if(channel&&this.huirenDraftMap[channel-1]&&this.huirenDraftMap[channel-1]!==position){this.huirenMapError='该CH已绑定其它位置';return;}
   this.huirenDraftMap=this.huirenDraftMap.map(p=>p===position?null:p);
   if(channel)this.huirenDraftMap[channel-1]=position;
   this.huirenMapError='';
  },
  huirenSaveMapping(){
   if(this.pyConnected||this.deviceConfigLocked)return;
   try{const mapping=validateHuirenMap(this.huirenDraftMap);this.huirenSettings.channelMap=mapping;this.huirenSettings.channelLabels=huirenLabels(mapping);
    this.huirenScanResults=[];this.huirenProgress='';this.huirenMessage='';this.resetImpedanceState();
    const first=mapping.findIndex(Boolean);this.huirenChannel=first<0?1:first+1;
    localStorage.setItem('bci.huiren.settings',JSON.stringify(this.huirenSettings));this.onEegProfileChanged();this.huirenMappingOpen=false;
   }catch(error){this.huirenMapError=error.message;}
  },
  async huirenDisconnectToMap(){await this.returnEegStep('device');},
  huirenClearDraft(){if(!this.pyConnected&&!this.deviceConfigLocked){this.huirenDraftMap=Array(32).fill(null);this.huirenBinding=0;}},
  async huirenExportMapping(){
   try{
    const data={deviceProfileId:HUIREN_ID,channelMap:validateHuirenMap(this.huirenSettings.channelMap)};
    const contents=JSON.stringify(data,null,2);
    if(this.hasBridge){const result=await this.tauriGlobal.core.invoke('export_eeg_files',{files:[{name:'Huiren-channel-mapping.json',contents}]});this.deviceConfigMessage='映射已导出：'+result.path;return;}
    const url=URL.createObjectURL(new Blob([contents],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='Huiren-channel-mapping.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
   }catch(error){this.deviceConfigMessage='导出失败：'+error.message;}
  },
  async huirenImportMapping(event){
   if(this.pyConnected||this.deviceConfigLocked)return;
   try{const file=event.target.files?.[0];if(!file)return;if(file.size>16384)throw Error('映射文件过大');const data=JSON.parse(await file.text());if(data.deviceProfileId!==HUIREN_ID)throw Error('不是慧仁设备映射');this.huirenDraftMap=validateHuirenMap(data.channelMap);this.huirenSelectPosition(this.huirenSelectedPosition);this.huirenMapError='';}
   catch(error){this.huirenMapError=error.message;}finally{event.target.value='';}
  },
  async huirenRefreshPorts(){if(!this.hasBridge||this.huirenPortsBusy)return;this.huirenPortsBusy=true;try{
   const r=await this.requestProtocol('py','/bci/huiren/ports',{},text=>{this.deviceConfigMessage=text;});
   if(!r||r.kind==='error')return;this.huirenPorts=r.payload.ports||[];this.deviceConfigMessage=this.huirenPorts.length?'串口列表已更新':'未发现可用串口';
  }finally{this.huirenPortsBusy=false;}},
  async huirenMeasure(all=false){
   if(!this.huirenCanMeasure)return;
   this.huirenBusy=true;this.huirenCancel=false;this.huirenScanResults=[];this.huirenProgress='';
   const epoch=this.connectionEpoch||0;let aborted=false;
   const active=()=>!this.huirenCancel&&!this.huirenDisposed&&epoch===(this.connectionEpoch||0)&&this.pyConnected;
   const channels=all?this.huirenMappedChannels.map(c=>c.channel):[Number(this.huirenChannel)];
   try{
    for(const channel of channels){
     if(!active())break;
     this.huirenChannel=channel;let success=false,detail='';
     for(let attempt=1;attempt<=2&&active();attempt++){
      this.huirenProgress=`${all?`${channels.indexOf(channel)+1}/${channels.length} · `:''}CH${String(channel).padStart(2,'0')} · 第 ${attempt}/2 次`;
      const r=await this.requestProtocol('py','/bci/device/impedance',{channel,quietConfirmed:true},()=>{});
      if(!active())break;
      if(r&&r.kind!=='error'){applyPyProtocolMessage(this,r);success=true;break;}
      detail=r?.payload?.message||'响应未确认，请重新连接后重试';
      if(r?.payload?.impedance)applyPyProtocolMessage(this,{kind:'response',source:'py',path:'/bci/device/impedance',payload:{contactQuality:r.payload.impedance}});
      if(!r?.payload?.retryable){aborted=true;break;}
      this.huirenMessage=`CH${String(channel).padStart(2,'0')}：${detail}${attempt===1?'；恢复后重试':''}`;
      if(attempt===1)await new Promise(resolve=>setTimeout(resolve,250));
     }
     if(!active())break;
     this.huirenScanResults.push({channel,success,detail:success?'已完成':detail});
     if(aborted)break;
    }
    if(this.huirenDisposed||epoch!==(this.connectionEpoch||0))return;
    const completed=this.huirenScanResults.filter(r=>r.success).length;
    const failed=this.huirenScanResults.filter(r=>!r.success).map(r=>`CH${String(r.channel).padStart(2,'0')}`);
    const last=this.huirenScanResults.at(-1);
    this.huirenProgress=`已完成 ${this.huirenScanResults.length}/${channels.length} · 成功 ${completed} · 失败 ${failed.length}`;
    this.huirenMessage=this.huirenCancel?'检测已停止':aborted?`检测中止于 CH${String(last?.channel||this.huirenChannel).padStart(2,'0')}：${last?.detail||'连接状态异常'}；请重新连接`:failed.length?`检测结束，失败通道：${failed.join('、')}`:'检测已完成';
   }finally{this.huirenBusy=false;}
  },
  async huirenStop(){this.huirenCancel=true;if(!this.huirenBusy||!this.hasBridge||!this.isHuiren)return;
   try{await this.requestProtocol('py','/bci/huiren/impedance/stop',{},()=>{});}catch{}
  },
 },
};
