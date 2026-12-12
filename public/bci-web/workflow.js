export const workflowMixin = {
  data() {
    return { eegStage: 'device', workflowBusy: false, workflowError: '',
      streamBusy: false, connectBusy: false, paradigmPage: 'choose', robotParadigmKind:'fingers', miPage: 'calibration',
      workflowClock: null, workflowPoll: null, workflowPollBusy: false, legacyMiActive: false, legacyMiBusy:false, legacyCue:'', legacyCueRemaining:0, legacyCueTimer:null, legacyMarkerEvents:[], ssvepPrediction: null };
  },
  computed: {
    acquisitionMode() { return this.selectedEegProfileId === 'offline_replay' ? 'replay' : 'live'; },
    workflowLocked() { return this.huirenBusy || this.workflowBusy || this.streamBusy || this.connectBusy || this.recordingBusy || this.miBusy || this.ssvepBusy || this.impedanceBusy || this.contactPolicyBusy; },
    eegStageTitle() { return { device: '设备连接', contact: '接触检查', acquisition: '脑电采集' }[this.eegStage]; },
    availableDeviceProfiles() { return this.deviceProfiles.filter(p => p.id !== 'offline_replay'); },
  },
  mounted() {
    this.workflowClock = setInterval(() => { this.contactNow = Date.now(); }, 500);
    this.workflowPoll = setInterval(async () => {
      if (!this.hasBridge || this.isReplayDevice || this.connectionRecovering || this.workflowPollBusy) return;
      this.workflowPollBusy = true;
      try { await this.refreshPyStatus(false); } finally { this.workflowPollBusy = false; }
    }, 1500);
  },
  beforeUnmount() { clearInterval(this.workflowClock); clearInterval(this.workflowPoll); clearInterval(this.legacyCueTimer); },
  watch: {
    async pyConnected(connected) {
      if (!connected) { this.stopImpedanceMonitor(); this.miStopOnline(); this.eegStage='device';this.impedanceOpen=false;this.contactResumeMonitor=false;if(this.miWB.active&&!this.miWB.paused)this.miPause('设备断开');if(this.isRecording)this.getRecordingStatus(); }
      else if(this.eegStage==='device') {
        this.eegStage='acquisition';this.impedanceOpen=false;
        if(!this.pyStreaming&&!this.connectBusy&&!this.workflowBusy&&!this.connectionRecovering)await this.startStream(false);
      }
    },
    pyStreaming(streaming) {
      if(streaming){this.stopImpedanceMonitor();this.impedanceOpen=false;this.eegStage='acquisition';}
    },
    eegStage() { Vue.nextTick(() => this.renderWave()); },
    miPage() { Vue.nextTick(() => this.miRenderMonitor()); },
    paradigmPage() { Vue.nextTick(() => this.miRenderMonitor()); },
  },
  methods: {
    chooseAcquisitionMode(mode) {
      if (this.deviceConfigLocked || this.workflowLocked) return;
      this.selectedEegProfileId = mode === 'replay' ? 'offline_replay' : 'boruien_eeg32pro';
      this.onEegProfileChanged();
    },
    async openParadigm(page) {
      const requestedMi = page === 'mi'; if(requestedMi)page='humanoid';
      if (this.miBusy || this.ssvepBusy || this.textTaskBusy || this.taskBusy) return;
      if (this.paradigmPage !== page) {
        if(this.taskRunning) await this.taskStopCollection('切换任务');
        if (this.miWB.active && !this.miWB.paused) await this.miPause('切换任务页面');
        this.miStopOnline(); this.miPractice = false; if(this.attentionRunning)this.attentionStop(); if(this.textTaskRunning)await this.textTaskStop('切换任务');
      }
      if(this.taskModes && this.paradigmPage!==page){this.taskModes[this.paradigmPage]=this.taskMode;this.taskMode=this.taskModes[page]||'collection';}
      this.paradigmPage = page;
      if(requestedMi){this.taskMode='collection';if(this.$nextTick)await this.$nextTick();this.$refs?.robotCollector?.selectKind('mi');}
      if(this.$nextTick) this.$nextTick(()=>{
        if(typeof document!=='undefined') document.querySelector(page==='choose'?'.task-list-heading':'.task-toolbar')?.scrollIntoView({block:'start',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
      });
    },
    prepareEeg() { this.selectTab('eeg'); },
    async haltAcquisition() {
      this.stopImpedanceMonitor(); this.impedanceOpen = false;
      this.miStopOnline(); this.miPractice = false;
      if (this.miWB.active) {
        await this.miStop();
        if (this.miWB.active) throw new Error(this.miError || '训练未停止');
      }
      if (this.legacyMiActive) {
        const result = await this.requestProtocol('core', '/web/mi/training/stop', {
          sessionId: this.miTrainingSessionId, trainingName: this.miTrainingName, reason: 'normal_complete',
        }, text => { this.miTrainingResultText = text; });
        const status = await this.tauriGlobal.core.invoke('get_recording_status');
        this.legacyMiActive = (status.activeTrainingSessions || []).includes(this.miTrainingSessionId);
        if (this.legacyMiActive) throw new Error(this.miTrainingResultText);
        clearInterval(this.legacyCueTimer); this.legacyCue = ''; this.legacyCueRemaining = 0;
      }
      if (this.isRecording || this.recordingUnknown) {
        await this.stopRecording();
        if (this.isRecording || this.recordingUnknown) throw new Error('录制未停止');
      }
      if (this.pyStreaming) {
        const result = await this.stopStream();
        if (!result || this.pyStreaming) throw new Error(this.streamResultText || '采集未停止');
      }
    },
    async returnEegStep(step) {
      if(step==='contact')return this.toggleImpedancePanel();
      if (this.workflowLocked) return false;
      this.workflowBusy = true; this.workflowError = '';
      try {
        await this.haltAcquisition();
        if (this.contactOverrideEnabled && this.pyConnected) {
          const override = await this.requestProtocol('py', '/bci/device/contact-override', { enabled:false }, text => { this.impedanceMessage = text; });
          if (!override || override.kind === 'error') throw new Error(this.impedanceMessage || '无法清除质量风险确认');
        }
        if (step === 'device') {
          const response = await this.requestProtocol('py', '/bci/device/disconnect', {}, text => { this.streamResultText = text; });
          if (!response || response.kind === 'error' || this.pyConnected) throw new Error(this.streamResultText || '断开失败');
          this.resetImpedanceState(); this.eegStage = 'device';
        } else {
          if (!this.pyConnected) throw new Error('设备已断开');
          this.resetImpedanceState(); this.eegStage = 'contact'; this.impedanceOpen = true;
          await this.refreshImpedance();
        }
        return true;
      } catch (error) { this.workflowError = this.formatError(error); return false; }
      finally { this.workflowBusy = false; }
    },
  },
};
