import { applyPyProtocolMessage } from './app-state.js';

export const replayDeviceMixin = {
  data() {
    return { replaySettings: { sourceMode:'demo',filePath:'',loop:true,chunkMs:100,samplingRate:500,csvHasTime:true,csvUnit:'uV',channelLabels:'' },
      replayState:null, replayBusy:false, replayUploading:false, replayUploadCancelled:false, replayProgress:0,
      replayMessage:'', replaySeekSeconds:0,
      replayContactChannel:'', replayContactValue:50, replayTimer:null, replayPollBusy:false };
  },
  computed: {
    isReplayDevice() { return (this.pyDeviceProfileId || this.selectedEegProfileId) === 'offline_replay'; },
    replayNextStep() {
      if (this.eegDataMode === 'offline') return '当前只在浏览离线文件。用上方测试入口，或点击文件旁的“用此文件做虚拟设备测试”。';
      if (this.selectedEegProfileId !== 'offline_replay') return '第 1 步：点击“进入离线回放测试”。';
      if (!this.pyConnected) return '第 2 步：点击“连接虚拟设备”，连接后才能设置模拟接触值。';
      if (!this.pyStreaming && !this.impedancePassed) return '第 3 步：设置模拟颜色，确认安静，应用设置并等待连续三次检测通过。';
      if (!this.pyStreaming) return '第 4 步：接触检查已通过，向下点击“开始采集”。';
      return '第 5 步：正在送出 EEG；可开始录制，或前往 MI 工作台测试。';
    },
    replayContactPreset() {
      const values=Object.values(this.replayState?.contactValues || {});
      if (!values.length) return '';
      if (values.every(v=>Number(v)===50)) return 'good';
      if (values.every(v=>Number(v)===120)) return 'yellow';
      if (values.filter(v=>Number(v)===200).length===1 && values.every(v=>[50,200].includes(Number(v)))) return 'bad';
      return 'custom';
    },
    replayContactChannels() { return this.replayState?.channelLabels || []; },
  },
  mounted() { this.replayTimer = setInterval(() => this.pollReplayState(), 1000); },
  beforeUnmount() { clearInterval(this.replayTimer); },
  methods: {
    async enterReplayTest() {
      if (this.deviceConfigLocked) { this.deviceConfigMessage='先停止采集与录制，并断开设备再进入测试。'; return; }
      this.selectedEegProfileId='offline_replay'; this.deviceSelectionDirty=true;
      if (this.eegDataMode==='offline') this.closeOfflineEeg();
      this.impedanceOpen=false;this.eegStage='device';this.selectTab('eeg');
      if (await this.applyDeviceConfiguration()) this.replayMessage='测试设备已配置。下一步点击“连接虚拟设备”，然后设置模拟颜色并检查。';
    },
    async useViewedFileForReplay() {
      if (this.deviceConfigLocked || this.replayUploading || !this.offlineSourceFile) return;
      const file=this.offlineSourceFile;
      this.selectedEegProfileId='offline_replay';this.deviceSelectionDirty=true;
      if (!await this.importReplayFile({target:{files:[file],value:''}})) return;
      this.closeOfflineEeg();this.impedanceOpen=false;this.eegStage='device';this.selectTab('eeg');
      if (await this.applyDeviceConfiguration()) this.replayMessage='已使用 '+file.name+' 作为虚拟设备来源。先连接虚拟设备，再检查模拟接触质量。';
    },
    async replayCall(action,payload={}) {
      if (!this.hasBridge) throw new Error('需要在桌面客户端使用回放虚拟设备');
      const r=await this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py','/bci/replay/'+action,payload)});
      if(r.kind==='error')throw new Error(r.payload?.message || '回放操作失败');
      if(r.payload && 'status' in r.payload) {applyPyProtocolMessage(this,r);this.replayState=r.payload.replay || null;}
      return r.payload;
    },
    async pollReplayState() {
      if (!this.hasBridge || this.pyDeviceProfileId!=='offline_replay' || this.replayPollBusy) return;
      this.replayPollBusy=true;
      try { await this.replayCall('status'); }
      catch(e) {this.replayMessage=this.formatError(e);}
      finally {this.replayPollBusy=false;}
    },
    async replayAction(action,payload={}) {
      if(this.replayBusy)return;
      this.replayBusy=true;
      try {await this.replayCall(action,payload);this.replayMessage=({pause:'已暂停',resume:'回放已恢复。',seek:'位置已更新',contact:'模拟值已更新'})[action] || '操作完成';
        if(action==='seek'||action==='contact')this.resetImpedanceState();
        return true;}
      catch(e){this.replayMessage=this.formatError(e);return false;}
      finally{this.replayBusy=false;}
    },
    async importReplayFile(event) {
      const file=event.target.files?.[0]; if(!file)return;
      if(this.deviceConfigLocked){this.replayMessage='请先断开设备再导入';return;}
      this.replayUploading=true;this.replayUploadCancelled=false;this.replayProgress=0;let id=null;
      try {
        id=(await this.replayCall('upload-start',{name:file.name,size:file.size})).uploadId;
        const size=128*1024;
        for(let offset=0;offset<file.size;offset+=size){
          if(this.replayUploadCancelled)throw new Error('已取消导入');
          const bytes=new Uint8Array(await file.slice(offset,offset+size).arrayBuffer());
          let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
          await this.replayCall('upload-chunk',{uploadId:id,offset,data:btoa(binary)});
          this.replayProgress=Math.min(100,Math.round((offset+bytes.length)/file.size*100));
        }
        if(this.replayUploadCancelled)throw new Error('已取消导入');
        const result=await this.replayCall('upload-finish',{uploadId:id});id=null;
        this.replaySettings.filePath=result.filePath;this.replaySettings.sourceMode='file';
        this.deviceSelectionDirty=true;
        this.replayMessage='已导入 '+file.name;
        return true;
      } catch(e) {this.replayMessage=this.formatError(e);if(id)try{await this.replayCall('upload-cancel',{uploadId:id});}catch(_){} return false; }
      finally{this.replayUploading=false;event.target.value='';}
    },
    async presetReplayContact(preset) {
      const labels=this.replayContactChannels;if(!labels.length)return;
      const values=Object.fromEntries(labels.map(l=>[l,preset==='yellow'?120:50]));
      if(preset==='bad')values[labels.includes('C3')?'C3':labels[0]]=200;
      await this.replayAction('contact',{values});
    },
    async setOneReplayContact() {
      if(!this.replayContactChannel){this.replayMessage='请先选择通道';return;}
      await this.replayAction('contact',{values:{[this.replayContactChannel]:Number(this.replayContactValue)}});
    },
    replayTime(v) {const s=Math.max(0,Number(v)||0);return Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');},
  },
};
