export const NINE='F3,FZ,F4,C3,CZ,C4,P3,PZ,P4';
export const ATC22='FZ,FC3,FC1,FCZ,FC2,FC4,C5,C3,C1,CZ,C2,C4,C6,CP3,CP1,CPZ,CP2,CP4,P1,PZ,P2,POZ';
export const MOTOR32='FC5,FC3,FC1,FCZ,FC2,FC4,FC6,C5,C3,C1,CZ,C2,C4,C6,CP5,CP3,CP1,CPZ,CP2,CP4,CP6,F3,FZ,F4,T7,T8,P3,PZ,P4,PO3,PO4,OZ';
import { withDeadline } from './async-control.js';
import { suggestDisplayRange } from './display-layout.js';
import { displayBuffer } from './eeg-tools.js';
import { renderWaveform, hitTestWaveformChannel } from './waveform.js';
const phases = ['imagery', 'rest'];
const names = { left: '左手', right: '右手', rest: '静息', feet:'双脚', uncertain: '不确定' };
const phaseNames = { cue:'提示 · 保持放松', idle: '准备', preparing: '准备', rest: '休息', block_rest: '区块休息', imagery: '任务', paused: '已暂停', stopped: '已结束' };

export const miWorkbenchMixin = {
  data() {
    return {
      miWB: { active: false, paused: false, counts: {}, current: null, job: { state: 'idle' }, exportJob: { state: 'idle' } },
      miModelName:'',miRenameName:'',miConfig: { engine:'nine', subject: '', blocks: 4, perClass: 10, channels: NINE, seed: Math.floor(Math.random()*2147483647), ptpLimit: 200, itiJitter: 1, blockRest: 30,
        durations: { imagery: 4, rest: 4 } },
      miParticipantExpanded: false, miFullscreenBusy: false, miWasWindowFullscreen: false, miPreviousFocus: null, miNativeFullscreen: false,
      miBusy: false, miError: '', miStatusText: '待采集',
      miChecklist: false, miPracticeGeneration:0, miPractice: false, miPracticeLabel: 'left', miPracticeAnimated: true, miGuidanceAnimated: false,
      miDisplayPhase: 'idle', miDisplayLabel: 'rest', miCountdown: 0, miGeneration: 0, miTimer: null, miPollBusy: false,
      miMonitorPaused: false, miMonitorAll: false, miMonitorFocus: null, miMonitorSeconds: 8, miMonitorUv: 25,
      miMonitorFilter: '0.5-40', miTimeline: [], miReviewTrial: null, miReviewBuffer: null, miReviewReason: '', miReviewFilter:'0.5-40', miReviewUv:25, miReviewAuto:true, miReviewNotch:50, miReviewGeneration:0,
      miSavedModels: [], miSelectedModel: '', miSessions: [], miSelectedSession: '', miModelInput: '', miPrediction: null, miMinScore: .65,
      miPredictionAt: '', miPredictionPending: false, miOnlineGeneration: 0, miOnline: false, miOnlineTimer: null, miPredictBusy: false, miOnlineHistory: [],
    };
  },
  computed: {
    miSession() { return this.miWB.session || null; },
    miClassNames() { return names; },
    miClasses() { const engine=this.miWB.active?this.miSession?.config.engine:this.miConfig.engine;return ['v26','nine'].includes(engine)?['left','right','feet','rest']:engine==='atcnet'?['left','right','feet']:['left','right','rest']; },
    miMissingChannels(){const available=(this.liveWaveformBuffer.labels||[]).map(l=>l.toUpperCase());return String(this.miConfig.channels).split(',').filter(l=>!available.includes(l.trim().toUpperCase()));},
    miEngineLabel(){return {nine:'MI-Nine · 九通道四分类',atcnet:'ATCNet · 22 通道三分类',v26:'V26 · Motor-32',local_lda:'个体 LDA'}[this.miConfig.engine];},
    miEngineGuide(){return this.miConfig.engine==='atcnet'?'左手 / 右手 / 双脚；提示 4 秒后想象 4 秒，休息 2 秒。无静息类别。':['nine','v26'].includes(this.miConfig.engine)?'左手 / 右手 / 双脚 / 静息；任务 4 秒，分析第 0.5–4 秒，休息 4 秒。':'左手 / 右手 / 静息；按设置时长采集。';},
    miPhaseNames() { return phaseNames; },
    miParticipantLabel() { return this.miPractice ? this.miPracticeLabel : this.miDisplayLabel; },
    miParticipantTaskVisible() {
      return (this.miPractice&&['cue','imagery'].includes(this.miDisplayPhase)) || (this.miWB.active && !this.miWB.paused && ['cue','imagery'].includes(this.miDisplayPhase));
    },
    miHandMoving() {
      if(this.miConfig.engine!=='local_lda')return false;
      return this.miPractice ? this.miPracticeAnimated : this.miGuidanceAnimated && this.miDisplayPhase === 'imagery';
    },
    miParticipantTitle() {
      if (this.miWB.paused) return '已暂停';
      if (this.miParticipantTaskVisible) return (this.miDisplayPhase==='cue'?'准备 · ':'')+names[this.miParticipantLabel];
      if(this.miPractice&&this.miDisplayPhase==='rest')return '休息';
      if (this.miDisplayPhase === 'block_rest') return '休息';
      if (this.miWB.active) return this.miDisplayPhase === 'preparing' ? '准备' : '休息';
      return this.miDisplayPhase === 'stopped' ? '已结束' : '准备';
    },
    miLiveLabel() {
      if (!this.miOnline) return '未启动识别';
      if (this.miPredictionPending && !this.miPrediction) return '正在读取脑电';
      return this.miPrediction ? (names[this.miPrediction.label] || '不确定') : '等待有效窗口';
    },
    miTrainReady() { return this.miTrainingNeeds.length === 0 && this.miSession?.classes?.join(',') === this.miClasses.join(','); },
    miTrainingNeeds() {
      if (!this.miSession) return [];
      const last = this.miSession.config.blocks - 1;
      return this.miClasses.flatMap(label => {
        const good = this.miSession.trials.filter(t => t.label === label && t.accepted && t.quality.valid);
        const train = good.filter(t => t.block !== last).length;
        const test = good.filter(t => t.block === last).length;
        const isV26=['v26','nine'].includes(this.miSession.config.engine);const isATC=this.miSession.config.engine==='atcnet';const buffer=isV26?this.miSession.trials.filter(t=>t.accepted&&t.quality.valid&&t.block!==last).slice(0,20):[];const usable=train-buffer.filter(t=>t.label===label).length;return usable < (isV26?5:isATC?6:30) || test < (isV26||isATC?5:10) ? [{label, train:usable, test}] : [];
      });
    },
    miLoadedModelName() {
      const m=this.miWB.model;
      return m ? `${m.name || m.subject || this.miSession?.config.subject || '受试者'} · ${new Date(m.createdAt).toLocaleDateString()}` : '未选择模型';
    },
    miReport() { return this.miWB.job?.metadata?.report || this.miWB.model?.report || null; },
    miModelPassed() {
      const engine=this.miWB.model?.engine||'local_lda';if(this.miWB.model&&engine!==this.miConfig.engine)return false;
      const r = this.miWB.model?.report;
      if(this.miWB.model?.pretrained)return true;return !!r && r.accuracy >= .5 && r.macroF1 >= .5 && r.recall.every(v => v >= 1/(r.classes?.length||3));
    },
    miMonitorIndices() {
      void this.waveformRevision;
      const labels = this.liveWaveformBuffer.labels || [];
      const wanted=NINE.split(',');
      const normalized=labels.map(l=>l.trim().toUpperCase());
      return this.miMonitorAll?labels.map((_,i)=>i):wanted.map(l=>normalized.indexOf(l)).filter(i=>i>=0);
    },
    miTrials() { return [...(this.miSession?.trials || [])].reverse(); },
    miPlanCount() { return Number(this.miConfig.blocks) * Number(this.miConfig.perClass) * (['v26','nine'].includes(this.miConfig.engine)?4:3); },
    miEstimatedMinutes() { return ((this.miPlanCount * (Object.values(this.miConfig.durations).reduce((a, b) => a + Number(b), 0)+(this.miConfig.engine==='atcnet'?4:0)) + Math.max(0, Number(this.miConfig.blocks) - 1) * Number(this.miConfig.blockRest) + 3) / 60).toFixed(1); },
  },
  mounted() {
    this.miTimer = setInterval(() => this.miPoll(), 800);
    document.addEventListener('visibilitychange', this.miVisibilityChanged);
    window.addEventListener('pagehide', this.miPageHide);
    window.addEventListener('keydown', this.miEmergencyKey);
    document.addEventListener('fullscreenchange', this.miFullscreenChanged);
    if (this.hasBridge) this.miPoll();
  },
  beforeUnmount() {
    clearInterval(this.miTimer); this.miGeneration++;this.miPracticeGeneration++; this.miStopOnline();
    document.removeEventListener('visibilitychange', this.miVisibilityChanged);
    window.removeEventListener('pagehide', this.miPageHide);
    window.removeEventListener('keydown', this.miEmergencyKey);
    document.removeEventListener('fullscreenchange', this.miFullscreenChanged);
    document.body.classList.remove('participant-open');
  },
  methods: {
    async miEngineChanged(){if(this.miWB.active)return;this.miConfig.channels={nine:NINE,atcnet:ATC22,v26:MOTOR32,local_lda:'C3,CZ,C4'}[this.miConfig.engine];this.miConfig.durations={imagery:this.miConfig.engine==='local_lda'?5:4,rest:this.miConfig.engine==='atcnet'?2:4};this.miPractice=false;this.miGuidanceAnimated=false;this.miChecklist=false;this.miPrediction=null;if(this.hasBridge)await this.miAction('clear-model');},
    async miPrepareV26(){const engine=this.miConfig.engine==='local_lda'?'nine':this.miConfig.engine;await this.miAction('v26-prepare',{engine});},
    async miRenameModel(){const name=this.miRenameName.trim();if(!name||!this.miSelectedModel)return;const r=await this.miAction('rename-model',{modelId:this.miSelectedModel,name});if(r){this.miRenameName='';await this.miListModels();}},
    miChangePage(page) {
      if (this.miWB.active && page !== 'calibration') return;
      if (page !== 'online') this.miStopOnline();
      this.miPage=page; this.miError='';
      if (page === 'online') this.miListModels();
    },
    async miSupplement() { this.miPage='calibration'; this.miChecklist=true; await this.miStart(true); },
    async miCall(action, payload = {}) {
      if (this.diagnosticPreview && ['start','supplement','resume','next','phase','train','predict'].includes(action)) throw new Error('请停止连接诊断并完成接触检测后再训练或预测');
      if (!this.hasBridge) throw new Error('此流程需要桌面本地协议桥；网页预览不能产生真实训练数据');
      const response = await this.tauriGlobal.core.invoke('protocol_request', {
        message: this.createEnvelope('py', '/bci/mi/workbench/' + action, payload),
      });
      if (response.kind === 'error') throw new Error(response.payload?.message || 'MI 请求失败');
      return response.payload;
    },
    miApply(state) {
      if (!state || !('active' in state)) return;
      if (this.miWB.active && !this.miWB.paused && (!state.active || state.paused)) this.miGeneration++;
      this.miWB = state;
      if (state.paused) { this.miDisplayPhase = 'paused'; this.miCountdown = 0; }
      if (!state.active && !this.miPractice) this.miDisplayPhase = 'stopped';
      if (state.job?.modelPath) this.miModelInput = state.job.modelPath;
    },
    async miPoll() {
      if (!this.hasBridge || this.miPollBusy) return;
      this.miPollBusy = true;
      try { this.miApply(await this.miCall(this.miWB.active && !document.hidden ? 'heartbeat' : 'status')); }
      catch (e) { if (this.miWB.active || this.miOnline) { this.miError = this.formatError(e); this.miGeneration++; this.miStopOnline(); } }
      finally { this.miPollBusy = false; }
    },
    async miAction(action, payload = {}) {
      if (this.miBusy) return;
      this.miBusy = true; this.miError = '';
      try { const result = await this.miCall(action, payload); this.miApply(result); return result; }
      catch (e) { this.miError = this.formatError(e); return null; }
      finally { this.miBusy = false; }
    },
    async miStart(supplement = false) {
      this.miStopOnline(); this.miPrediction = null; this.miPractice = false;
      if (!this.miChecklist) { this.miError = '请确认受试者理解想象任务，放松身体，并保持中央注视。'; return; }
      if (this.eegDataMode === 'offline') this.closeOfflineEeg();
      const p = { ...this.miConfig, guidanceAnimated:this.miGuidanceAnimated, channels: this.miConfig.channels.split(/[,，]/).map(s => s.trim().toUpperCase()).filter(Boolean) };
      if(this.collectionFinishPromise)await this.collectionFinishPromise;if(this.collectionActive){this.miError='请先结束当前任务并保存原始脑电';return;}
      try{const naming=await this.requestRecordingName('mi-formal',{subject:p.subject});if(!naming)return;p.recordingName=naming.recordingName;p.subject=naming.subjectId;this.miConfig.subject=naming.subjectId;}
      catch(e){this.miError=e.message;return;}
      const result = await this.miAction(supplement ? 'supplement' : 'start', p);
      if (result?.active) { this.miTimeline = []; this.miStatusText = '采集中'; this.miRun(); }
    },
    async miRun() {
      const generation = ++this.miGeneration;
      const valid = () => generation === this.miGeneration && this.miWB.active && !this.miWB.paused;
      let previousBlock = null;
      try {
        if (document.hidden) { await this.miPause('被试屏不可见'); return; }
        this.miDisplayPhase = 'preparing';
        await this.miCall('mark', {event:'preparing'});
        const readyAt = performance.now() + 3000;
        await new Promise(resolve => { const tick = () => { if (!valid()) return resolve(); this.miCountdown = Math.max(0, (readyAt-performance.now())/1000); if (!this.miCountdown) resolve(); else requestAnimationFrame(tick); }; tick(); });
        while (valid()) {
          const state = await this.miCall('next');
          if (!valid()) return;
          this.miApply(state);
          if (!state.active) { this.miStatusText = '采集完成'; if (!this.miParticipantExpanded) this.miPage = 'review'; return; }
          if (previousBlock !== null && previousBlock !== state.current.block) {
            this.miDisplayPhase = 'block_rest';
            await this.miCall('mark', {event:'block_rest', block:state.current.block});
            const end = performance.now() + Number(state.session.config.blockRest || 30) * 1000;
            const continued = await new Promise(resolve => {
              const tick = () => {
                if (!valid()) { resolve(false); return; }
                this.miCountdown = Math.max(0, (end - performance.now()) / 1000);
                if (this.miCountdown <= 0) resolve(true); else requestAnimationFrame(tick);
              }; tick();
            });
            if (!continued) return;
          }
          previousBlock = state.current.block;
          this.miDisplayLabel = state.current.label;
          if(state.session.config.engine==='atcnet'){
            this.miDisplayPhase='cue';await this.miCall('mark',{event:'cue',label:state.current.label});
            const end=performance.now()+4000;
            await new Promise(resolve=>{const tick=()=>{if(!valid())return resolve();this.miCountdown=Math.max(0,(end-performance.now())/1000);if(this.miCountdown<=0)resolve();else requestAnimationFrame(tick);};tick();});
          }
          for (const phase of phases) {
            if (!valid()) return;
            if (document.hidden) { await this.miPause('刺激页面不可见'); return; }
            this.miDisplayPhase = phase;
            const seconds = phase === 'rest' ? (state.current.restSeconds || state.session.config.durations.rest) : state.session.config.durations[phase];
            this.miCountdown = seconds;
            await Vue.nextTick();
            await new Promise(resolve => requestAnimationFrame(resolve));
            if (!valid()) return;
            const displayedAt = Date.now();
            const started = performance.now();
            this.miApply(await this.miCall('phase', { phase, displayedAt }));
            if (!valid()) return;
            this.miTimeline.unshift({ phase, label: this.miDisplayLabel, time: this.liveElapsedSeconds, at: displayedAt });
            if (this.miTimeline.length > 60) this.miTimeline.pop();
            const duration = seconds * 1000;
            const complete = await new Promise(resolve => {
              const tick = () => {
                if (!valid()) { resolve(false); return; }
                const remaining = duration - (performance.now() - started);
                this.miCountdown = Math.max(0, remaining / 1000);
                if (remaining <= 0) resolve(true); else requestAnimationFrame(tick);
              };
              tick();
            });
            if (!complete) return;
          }
        }
      } catch (e) {
        this.miError = this.formatError(e);
        this.miGeneration++;
        try { this.miApply(await this.miCall('pause', { reason: '任务调度失败：' + this.miError })); } catch (_) { /* watchdog preserves unfinished trial */ }
      }
    },
    async miPause(reason = '操作者暂停') {
      this.miGeneration++; this.miCountdown = 0;
      try { this.miApply(await this.miCall('pause', { reason })); }
      catch (e) { this.miError = this.formatError(e); }
    },
    async miResume() { const r = await this.miAction('resume'); if (r?.active && !r.paused) this.miRun(); },
    async miStop() { this.miGeneration++; this.miStopOnline(); this.miPractice = false; await this.miAction('stop'); this.miStatusText = '已保存到下方会话目录。'; },
    miVisibilityChanged() { if (document.hidden && this.miWB.active && !this.miWB.paused) this.miPause('切换窗口/刺激页面不可见'); },
    miPageHide() { if (this.miWB.active) { this.miGeneration++; this.miCall('pause', { reason: '刺激页面已关闭' }).catch(() => {}); } },
    miEmergencyKey(e) {
      if (e.code === 'Tab' && this.miParticipantExpanded) {
        const buttons = [...document.querySelectorAll('#mi-participant button:not(:disabled)')];
        if (buttons.length) {
          e.preventDefault(); const index = buttons.indexOf(document.activeElement);
          buttons[(index + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length].focus();
        }
        return;
      }
      if (e.code !== 'Escape') return;
      if (this.miWB.active && !this.miWB.paused) this.miPause('Esc 暂停');
      if (this.miParticipantExpanded) this.miExitFullscreen();
    },
    miFullscreenChanged() {
      if (!document.fullscreenElement && !this.miNativeFullscreen && this.miParticipantExpanded && !this.miFullscreenBusy) {
        if (this.miWB.active && !this.miWB.paused) this.miPause('退出全屏');
        this.miExitFullscreen();
      }
    },
    async miFullscreen() {
      if (this.miParticipantExpanded || this.miFullscreenBusy) return;
      this.miPreviousFocus = document.activeElement;
      this.miFullscreenBusy = true; this.miParticipantExpanded = true;
      document.body.classList.add('participant-open');
      await this.$nextTick();
      document.getElementById('mi-exit-fullscreen')?.focus();
      try {
        const nativeWindow = this.tauriGlobal?.window?.getCurrentWindow?.();
        if (nativeWindow) {
          this.miWasWindowFullscreen = await withDeadline(nativeWindow.isFullscreen(), 3000);
          this.miNativeFullscreen = true;
          if (!this.miWasWindowFullscreen) await withDeadline(nativeWindow.setFullscreen(true), 3000);
        } else await document.documentElement.requestFullscreen();
      } catch (e) { this.miError = '全屏：' + this.formatError(e); }
      finally { this.miFullscreenBusy = false; }
    },
    async miExitFullscreen() {
      if (this.miFullscreenBusy) return;
      this.miFullscreenBusy = true;
      try {
        if (this.miNativeFullscreen && !this.miWasWindowFullscreen)
          await withDeadline(this.tauriGlobal.window.getCurrentWindow().setFullscreen(false), 3000);
        else if (document.fullscreenElement) await document.exitFullscreen();
      } catch (e) { this.miError = '退出全屏：' + this.formatError(e); }
      finally {
        this.miParticipantExpanded = false; this.miNativeFullscreen = false;
        document.body.classList.remove('participant-open'); this.miFullscreenBusy = false;
        await this.$nextTick(); this.miPreviousFocus?.focus(); this.miRenderMonitor();
      }
    },
    async miStartPractice(label) {
      if(this.miWB.active||!this.miClasses.includes(label))return;
      try{await this.beginCollection('mi-practice',{label,mode:'practice',engine:this.miConfig.engine});}catch(e){this.miError=e.message;return;}
      const generation=++this.miPracticeGeneration;this.miPractice=true;this.miPracticeLabel=label;this.miPracticeAnimated=this.miConfig.engine==='local_lda';
      const sequence=[...(this.miConfig.engine==='atcnet'?[['cue',4]]:[]),['imagery',Number(this.miConfig.durations.imagery)],['rest',Number(this.miConfig.durations.rest)]];
      let outcome='completed';
      try{
       for(const [phase,seconds] of sequence){
        if(!this.miPractice||generation!==this.miPracticeGeneration){outcome='aborted';break;}
        this.miDisplayPhase=phase;await this.$nextTick();const end=performance.now()+seconds*1000;await this.collectionEvent('MI_PRACTICE_PHASE',{phase,label,mode:'practice',duration_s:seconds});
        await new Promise(resolve=>{const tick=()=>{if(!this.miPractice||generation!==this.miPracticeGeneration)return resolve();this.miCountdown=Math.max(0,(end-performance.now())/1000);if(this.miCountdown<=0)resolve();else requestAnimationFrame(tick);};tick();});
       }
      }catch(e){outcome='marker_error';this.miError=e.message;}
      finally{this.miPractice=false;this.miDisplayPhase='idle';this.miCountdown=0;await this.finishCollection('mi-practice',outcome).catch(e=>{this.miError=e.message;});}
    },
    miRenderMonitor() {
      if (this.activeTab !== 'paradigm' || !(this.paradigmPage === 'mi' || (this.paradigmPage === 'humanoid' && this.robotParadigmKind === 'mi'))) return;
      if (this.miPage === 'review') { this.miRenderReview(); return; }
      if (this.miPage === 'model' || this.miPage === 'online') {
        const canvas=document.getElementById('mi-service-waveform');
        if (canvas) {
          const indices=this.miMonitorIndices.filter(i=>this.liveWaveformBuffer.channels[i]?.length);
          const buffer={...this.liveWaveformBuffer,channels:indices.map(i=>this.liveWaveformBuffer.channels[i]),labels:indices.map(i=>this.liveWaveformBuffer.labels[i])};
          renderWaveform(canvas,buffer,{channelIndices:buffer.channels.map((_,i)=>i),sensitivity:this.miMonitorUv,
            windowSeconds:this.miMonitorSeconds,markers:this.legacyMarkerEvents,
            windowStartSeconds:this.liveElapsedSeconds-this.miMonitorSeconds,windowEndSeconds:this.liveElapsedSeconds});
        }
        return;
      }
      if (this.miPage !== 'calibration') return;
      if (!this.miMonitorPaused) {
        const canvas = document.getElementById('mi-waveform');
        const indices = this.miMonitorIndices.filter(i => this.liveWaveformBuffer.channels[i]?.length);
        const buffer = displayBuffer({ ...this.liveWaveformBuffer,
          channels: indices.map(i => this.liveWaveformBuffer.channels[i] || []),
          labels: indices.map(i => this.liveWaveformBuffer.labels[i]) }, this.miMonitorFilter, 0);
        if (canvas) renderWaveform(canvas, buffer, { channelIndices: buffer.channels.map((_, i) => i),
          sensitivity: this.miMonitorUv, windowSeconds: this.miMonitorSeconds, centerSignal:true, focusedChannel: indices.indexOf(this.miMonitorFocus) >= 0 ? indices.indexOf(this.miMonitorFocus) : null,
          markers: this.miTimeline.map(t => ({ time: t.time, label: this.miPhaseNames[t.phase], color: '#ba6c26' })),
          windowStartSeconds: this.liveElapsedSeconds - this.miMonitorSeconds, windowEndSeconds: this.liveElapsedSeconds });
      }
      this.miRenderReview();
    },
    miFocusChannel(e) {
      const c = hitTestWaveformChannel(e.currentTarget, this.miMonitorIndices, e.clientY);
      this.miMonitorFocus = this.miMonitorFocus === c ? null : c;
      this.miRenderMonitor();
    },
    async miInspect(t) {
      this.miError='';
      this.miReviewTrial = t; this.miReviewReason = t.reviewReason || ''; this.miReviewBuffer = null;
      if (!t.file) {this.miReviewGeneration++;return;}
      try {
        const generation=++this.miReviewGeneration;
        const result = await this.miCall('trial', { trialId: t.id, displayBand:this.miReviewFilter, notch:Number(this.miReviewNotch) });
        if(generation!==this.miReviewGeneration || this.miReviewTrial?.id!==t.id)return;
        this.miReviewBuffer = { channels: result.data, labels: result.channelLabels, samplingRate: result.samplingRate };
        if(this.miReviewAuto)this.miReviewUv=suggestDisplayRange(result.data,result.data.map((_,i)=>i),true);
        await Vue.nextTick(); this.miRenderReview();
      } catch (e) { this.miError = this.formatError(e); }
    },
    miRenderReview() {
      const canvas = document.getElementById('mi-review-waveform');
      if (canvas && this.miReviewBuffer) renderWaveform(canvas, this.miReviewBuffer, {
        channelIndices: this.miReviewBuffer.channels.map((_, i) => i), sensitivity: this.miReviewUv, centerSignal:true,
        windowSeconds: this.miSession?.config?.durations.imagery || 4 });
    },
    async miReview(accepted) {
      const r = await this.miAction('review', { trialId: this.miReviewTrial.id, accepted, reason: this.miReviewReason });
      if (r) this.miReviewTrial = r.session.trials.find(t => t.id === this.miReviewTrial.id);
    },
    async miListSessions() { try { this.miSessions = (await this.miCall('list')).sessions; } catch (e) { this.miError = this.formatError(e); } },
    async miLoadSession() {
      const r = await this.miAction('load-session', { sessionId: this.miSelectedSession });
      if (r) { this.miReviewTrial = null; this.miReviewBuffer = null; this.miStatusText = '会话已恢复，可审核、补采或重新训练。'; }
    },
    async miListModels() { try { this.miSavedModels = (await this.miCall('models')).models; } catch(e) { this.miError = this.formatError(e); } },
    async miSelectModel() { this.miStopOnline();const r=await this.miAction('select-model',{modelId:this.miSelectedModel});if(r?.model){this.miConfig.engine=r.model.engine||'local_lda';this.miConfig.channels=r.model.channels.join(',');} },
    miOpenOnline() { this.miChangePage('online'); },
    async miTrainModel() { this.miStopOnline(); if (!this.miTrainReady) return; await this.miAction('train',{name:this.miModelName.trim()||undefined}); },
    async miLoadModel() { this.miStopOnline(); await this.miAction('load-model', { modelPath: this.miModelInput }); },
    async miPredict() {
      if (this.miPredictBusy) return;
      this.miPredictBusy = true; this.miPredictionPending = true;
      const generation = this.miOnlineGeneration;
      try {
        const p = await this.miCall('predict', { minScore: this.miMinScore });
        if (generation !== this.miOnlineGeneration) return;
        if(this.collectionActive?.task==='mi-online')this.collectionEvent('MI_PREDICTION',{prediction:p,not_ground_truth:true}).catch(()=>{});
        this.miPrediction = p; this.miPredictionAt = new Date().toLocaleTimeString();
        this.miOnlineHistory.unshift({ label: p.label, at: new Date().toLocaleTimeString(), sample: p.sampleEnd });
        this.miOnlineHistory = this.miOnlineHistory.slice(0, 10);
        this.miError = '';
      } catch (e) { if (generation === this.miOnlineGeneration) { this.miPrediction = null; this.miError = this.formatError(e); this.miStopOnline(); } }
      finally { this.miPredictBusy = false; this.miPredictionPending = false; }
    },
    async miStartOnline() {
      if (this.miOnline || this.miPredictBusy) return;
      this.miPractice = false;
      if (!this.hasBridge || !this.pyStreaming || !this.miWB.eegFresh || this.miWB.active) { this.miError = '请先开始实时脑电采集，并结束校准采集'; return; }
      if (!this.miModelPassed) { this.miError = '模型尚未加载或未通过验证门槛'; return; }
      try{await this.recordModelWindow('mi-online',Number(this.miConfig.durations.imagery||4));await this.collectionEvent('MI_ONLINE_START',{labelSource:'model_prediction_not_ground_truth'});}catch(e){this.miError=e.message;return;}
      this.miOnlineGeneration++; this.miPrediction = null; this.miPredictionAt = ''; this.miOnlineHistory = [];
      this.miOnline = true; this.miPredict();
      this.miOnlineTimer = setInterval(() => this.miPredict(), 1000);
    },
    miStopOnline() { const wasOnline=this.miOnline;this.miOnlineGeneration++; this.miPrediction = null; this.miPredictionAt = ''; this.miOnline = false; clearInterval(this.miOnlineTimer); this.miOnlineTimer = null;if(wasOnline)return this.finishCollection('mi-online','completed').catch(e=>{this.miError=e.message;}); },
    miPercent(v) { return Number.isFinite(v) ? (v * 100).toFixed(1) + '%' : '—'; },
  },
};
