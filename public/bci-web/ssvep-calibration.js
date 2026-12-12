import { evaluateDisplayTiming } from './ssvep-display-timing.js';
import { withDeadline } from './async-control.js';

export const ssvepCalibrationMixin = {
  data() {
    return { ssvepSessionName:'',ssvepNameDialog:false,ssvepNameInput:'',ssvepNameError:'',ssvepNameResolve:null, ssvepPendingOnset:false,ssvepStimulusOnsetAtMs:null,ssvepDecoder:'fbcca',ssvepArchiveRename:'', ssvepEvaluationTarget:'', ssvepEvaluationStats:{total:0,correct:0,decided:0}, ssvepExportMessage:'', ssvepTrialHistory:[], ssvepHistoryOpen:false, ssvepCalibrationPresentation:'dual', ssvepGuided:false, ssvepGuidedIndex:0, ssvepGuidedTotal:16, ssvepTrialActive:false, ssvepCalibrationCounts:{A:0,B:0}, ssvepLastSavedArchive:'', ssvepPage: 'setup', ssvepAutoRefresh: true, ssvepScreenWidthCm: 53.1, ssvepViewingDistanceCm: 60, ssvepTargetAngle: 4, ssvepSeparationAngle: 20, ssvepGeometry: null, ssvepRefreshRate: 60, ssvepArchiveBusy: false, ssvepArchives: [], ssvepSelectedArchive: '',
      ssvepArchiveMessage: '', ssvepStimulusOpen: false, ssvepMeasuredFps: 0, ssvepTimingError: '',
      ssvepPredictionAt: '', ssvepContinuous: false, ssvepContinuousGeneration: 0, ssvepAnimation: null, ssvepStimulusEpoch: 0, ssvepFrameTimes: [], ssvepTimingStats:null };
  },
  computed: {
    ssvepStatusMessage() {
      if (this.ssvepPrediction) return this.ssvepPrediction.updated ? '已按 ' + this.ssvepPrediction.calibrationTarget + ' 保存' : '识别已完成';
      return this.ssvepResultText;
    },
  },
  beforeUnmount() { this.closeSsvepStimulus(); },
  methods: {
    async ssvepRenameArchive(){const name=this.ssvepArchiveRename.trim();if(!name||!this.ssvepSelectedArchive)return;this.ssvepArchiveBusy=true;try{await this.ssvepArchiveCall('rename',{sessionId:this.ssvepSelectedArchive,name});this.ssvepArchiveRename='';await this.listSsvepCalibrations();}catch(e){this.ssvepExportMessage=this.formatError(e);}finally{this.ssvepArchiveBusy=false;}},
    async ssvepRefreshModelState() {
      if(!this.hasBridge)return;
      try{const r=await this.ssvepArchiveCall('state');this.ssvepCalibrationCounts=r.counts;this.ssvepLastSavedArchive=r.sessionId||'';this.ssvepSessionName=r.name||'';}
      catch(e){this.ssvepArchiveMessage=this.formatError(e);}
    },
    async ssvepExportCalibration() {
      const id=this.ssvepSelectedArchive || this.ssvepLastSavedArchive;
      if(!id || this.ssvepBusy || this.ssvepContinuous)return;
      this.ssvepArchiveBusy=true;
      try{const r=await this.ssvepArchiveCall('export',{sessionId:id});this.ssvepExportMessage='已导出：'+r.filePath;}
      catch(e){this.ssvepExportMessage=this.formatError(e);}
      finally{this.ssvepArchiveBusy=false;}
    },
    ssvepLayout() { return { screenWidthCm:Number(this.ssvepScreenWidthCm), viewingDistanceCm:Number(this.ssvepViewingDistanceCm), targetAngle:Number(this.ssvepTargetAngle), separationAngle:Number(this.ssvepSeparationAngle) }; },
    ssvepLayoutPixels(viewportWidth, screenWidth, viewportHeight) {
      const layout=this.ssvepLayout();
      const {screenWidthCm:w,viewingDistanceCm:d,targetAngle:a,separationAngle:sep}=layout;
      if (![w,d,a,sep].every(Number.isFinite) || w<15 || w>200 || d<20 || d>200 || a<2 || a>10 || sep<8 || sep>40 || sep<=a*2) throw new Error('请检查屏幕尺寸、观看距离及目标间距');
      const pixelsPerCm=screenWidth/w;
      const size=2*d*Math.tan(a*Math.PI/360)*pixelsPerCm;
      const separation=2*d*Math.tan(sep*Math.PI/360)*pixelsPerCm;
      if (size+separation>viewportWidth-48 || size>viewportHeight-230) throw new Error('当前窗口空间不足，请扩大窗口或调整显示设置');
      return {size:Math.round(size),separation:Math.round(separation)};
    },
    ssvepUpdateGeometry() {
      this.ssvepGeometry=this.ssvepLayoutPixels(window.innerWidth,window.screen.width,window.innerHeight);
      const el=this.$refs.ssvepStimulusRoot;
      if (el) { el.style.setProperty('--target-size',this.ssvepGeometry.size+'px'); el.style.setProperty('--target-separation',this.ssvepGeometry.separation+'px'); }
    },
    ssvepGeometryChanged() {
      if (!this.ssvepStimulusOpen) return;
      this.ssvepResultText='显示区域已变化，请重新打开被试屏'; this.closeSsvepStimulus();
    },
    async ssvepOpenCalibration(label) { if(!this.ssvepSessionName){const ok=await this.resetSsvepCalibration();if(!ok)return;}this.ssvepCalibrationLabel=label; this.ssvepHistoryOpen=false; this.openSsvepStimulus(); },
    ssvepOpenOnline() { this.ssvepCalibrationLabel=''; this.openSsvepStimulus(); },
    ssvepMeasuredRefresh(fps) {
      const rates=[50,60,75,90,100,120,144,165,180,200,240];
      const closest=rates.reduce((a,b)=>Math.abs(b-fps)<Math.abs(a-fps)?b:a);
      return Math.abs(closest-fps)/closest<.03 ? closest : Math.round(fps);
    },
    async startSsvepContinuous() {
      if (this.ssvepContinuous || this.ssvepBusy || this.ssvepCalibrationLabel || this.ssvepEngine !== 'project1_online_tdca' || !this.ssvepStimulusOpen || !this.pyStreaming || !this.ssvepMeasuredFps || this.ssvepTimingError) return;
      this.ssvepContinuous = true;
      const generation = ++this.ssvepContinuousGeneration;
      try {
        while (this.ssvepContinuous && generation === this.ssvepContinuousGeneration) {
          if (!this.ssvepStimulusOpen || !this.pyStreaming || document.hidden || this.ssvepTimingError || this.ssvepCalibrationLabel) break;
          // Await each complete acquisition; never queue overlapping windows or update calibration.
          const result = await this.classifySsvep({keepResult:true});
          if (!result || result.kind === 'error' || !this.ssvepPrediction) break;
        }
      } catch (e) { this.ssvepResultText = this.formatError(e); }
      finally { if (generation === this.ssvepContinuousGeneration) this.stopSsvepContinuous(); }
    },
    stopSsvepContinuous() {
      this.ssvepContinuous = false; this.ssvepContinuousGeneration++;
      this.ssvepPrediction = null; this.ssvepPredictionAt='';
      if (this.ssvepBusy && this.hasBridge) this.ssvepArchiveCall('cancel').catch(e => { this.ssvepArchiveMessage = this.formatError(e); });
    },
    async ssvepArchiveCall(action, payload = {}) {
      const r = await withDeadline(() => this.tauriGlobal.core.invoke('protocol_request', {
        message: this.createEnvelope('py', '/bci/ssvep/calibration/' + action, payload),
      }), action === 'restore' ? 120000 : 12000);
      if (r.kind === 'error') throw new Error(r.payload?.message || '校准操作失败');
      return r.payload;
    },
    async listSsvepCalibrations() {
      if (!this.hasBridge) return;
      this.ssvepArchiveBusy = true;
      try { this.ssvepArchives = (await this.ssvepArchiveCall('list')).sessions; }
      catch (e) { this.ssvepArchiveMessage = this.formatError(e); }
      finally { this.ssvepArchiveBusy = false; }
    },
    async restoreSsvepCalibration() {
      this.ssvepArchiveBusy = true;
      try {
        const archived = this.ssvepArchives.find(item=>item.id===this.ssvepSelectedArchive);
        if (this.ssvepAutoRefresh && archived?.refreshRate) this.ssvepRefreshRate=archived.refreshRate;
        const r = await this.ssvepArchiveCall('restore', { sessionId: this.ssvepSelectedArchive,
          freqs: this.parseFreqs(this.ssvepFreqsInput), window_time: Number(this.ssvepWindowTime),
          channels: this.ssvepChannels.split(',').map(c => c.trim()).filter(Boolean), refreshRate: Number(this.ssvepRefreshRate), stimulusLayout:this.ssvepLayout() });
        this.ssvepCalibrationCounts=r.counts;this.ssvepLastSavedArchive=this.ssvepSelectedArchive;this.ssvepSessionName=archived?.name||'';
        this.ssvepArchiveMessage = `已恢复 ${r.adaptationTrials} 个校准试次 · A ${r.counts.A} / B ${r.counts.B}`;
      } catch (e) { this.ssvepArchiveMessage = this.formatError(e); }
      finally { this.ssvepArchiveBusy = false; }
    },
    ssvepAskName(){
      this.ssvepNameInput='校准 '+new Date().toLocaleString();this.ssvepNameError='';this.ssvepNameDialog=true;
      return new Promise(resolve=>{this.ssvepNameResolve=resolve;this.$nextTick(()=>this.$refs.ssvepNameField?.focus());});
    },
    ssvepFinishName(accept){const name=this.ssvepNameInput.trim();if(accept&&(!name||name.length>80)){this.ssvepNameError='请输入 1–80 个字符';return;}const resolve=this.ssvepNameResolve;this.ssvepNameResolve=null;this.ssvepNameDialog=false;resolve?.(accept?name:null);},
    async resetSsvepCalibration() {
      const name=await this.ssvepAskName();if(!name)return false;
      try {
        await this.ssvepArchiveCall('reset',{name});this.ssvepSessionName=name;
        this.ssvepPrediction = null; this.ssvepTrialHistory=[];this.ssvepHistoryOpen=false; this.ssvepCalibrationCounts={A:0,B:0}; this.ssvepLastSavedArchive='';
        this.ssvepArchiveMessage = '新校准已就绪';return true;
      } catch (e) { this.ssvepArchiveMessage = this.formatError(e); }
    },
    async openSsvepStimulus() {
      if (this.ssvepStimulusOpen) return;
      const freqs = this.parseFreqs(this.ssvepFreqsInput); let refresh = Number(this.ssvepRefreshRate);
      if (freqs.length !== 2 || freqs.some(f => f < 8 || f > 40 || f >= refresh / 2) || freqs[0] === freqs[1]) {
        this.ssvepResultText = '刺激屏需要两个不同频率，且低于显示刷新率的一半'; return;
      }
      try { this.ssvepLayoutPixels(window.innerWidth,window.screen.width,window.innerHeight); } catch(e) { this.ssvepResultText=e.message; return; }
      try{await this.beginCollection('ssvep',{frequencies:freqs,calibrationTarget:this.ssvepCalibrationLabel,decoder:this.ssvepDecoder,typingCandidate:this.typingSelected,layout:this.ssvepLayout()});}catch(e){this.ssvepResultText=e.message;return;}
      await this.ssvepRefreshModelState();
      this.ssvepPrediction=null;
      this.ssvepStimulusOpen = true; this.ssvepTimingError = ''; this.ssvepMeasuredFps = 0;
      await Vue.nextTick();
      this.ssvepUpdateGeometry();
      this.collectionEvent('SSVEP_SCREEN_ONSET',{calibrationTarget:this.ssvepCalibrationLabel,frequencies:freqs}).catch(e=>{this.ssvepResultText=e.message;this.closeSsvepStimulus();});
      window.addEventListener('resize',this.ssvepGeometryChanged);
      this.$refs.ssvepStimulusRoot?.focus();
      this.ssvepStimulusEpoch = performance.now();
      const openedAt=performance.now(); const times = []; let checkedAt = this.ssvepStimulusEpoch, timingCancelled = false, refreshDetected = false;
      const paint = now => {
        if (!this.ssvepStimulusOpen) return;
        if (document.hidden || !this.pyStreaming) { this.closeSsvepStimulus(); return; }
        if(this.ssvepTrialActive && this.ssvepPendingOnset){this.ssvepStimulusEpoch=now;this.ssvepStimulusOnsetAtMs=performance.timeOrigin+now;this.ssvepPendingOnset=false;this.collectionEvent('SSVEP_STIM_ONSET',{frequencies:freqs,calibrationTarget:this.ssvepCalibrationLabel,evaluationTarget:this.ssvepEvaluationTarget,presentationMode:this.ssvepCalibrationPresentation,typingCandidate:this.typingSelected,refreshRate:this.ssvepRefreshRate,timing:this.ssvepTimingStats},this.ssvepStimulusOnsetAtMs).catch(e=>{this.ssvepTimingError=e.message;this.closeSsvepStimulus();});}
        times.push(now);
        if (times.length > 121) times.shift();
        if (times.length >= 60 && now - openedAt >= 3000 && now - checkedAt >= 1000) {
          checkedAt = now;
          const fps = (times.length - 1) * 1000 / (now - times[0]);
          this.ssvepMeasuredFps = fps;
          if (this.ssvepAutoRefresh && !refreshDetected) { refresh = this.ssvepMeasuredRefresh(fps); this.ssvepRefreshRate=refresh; refreshDetected=true; }
          const intervals=times.slice(1).map((t,i)=>t-times[i]);
          const late=intervals.filter(dt=>dt>1500/refresh).length/intervals.length;
          const timing=evaluateDisplayTiming(intervals,refresh);
          this.ssvepTimingStats=timing.stats;
          this.ssvepTimingError=timing.message;
          if (this.ssvepTimingError) this.ssvepPrediction=null;
          if (this.ssvepTimingError && !timingCancelled) {
            timingCancelled = true;
            this.stopSsvepContinuous();
          }
        }
        [this.$refs.ssvepTargetA, this.$refs.ssvepTargetB].forEach((el, i) => {
          const hidden = this.ssvepCalibrationLabel && this.ssvepCalibrationPresentation==='single' && ['A','B'][i]!==this.ssvepCalibrationLabel;
          if (el) el.style.opacity = hidden ? '0' : !this.ssvepTrialActive || !this.ssvepMeasuredFps || this.ssvepTimingError ? '.15' : String(.1 + .9 * (1 + Math.cos(2 * Math.PI * freqs[i] * (now - this.ssvepStimulusEpoch) / 1000)) / 2);
        });
        this.ssvepAnimation = requestAnimationFrame(paint);
      };
      this.ssvepAnimation = requestAnimationFrame(paint);
    },
    async runSsvepStimulusTrial() {
      if (!this.ssvepMeasuredFps || this.ssvepTimingError || this.ssvepBusy || this.ssvepArchiveBusy || this.ssvepTrialActive) return;
      this.ssvepStimulusEpoch = performance.now(); this.ssvepTrialActive=true;
      try {
        await this.classifySsvep();
        if (this.ssvepPrediction?.updated) {
          this.ssvepCalibrationCounts=this.ssvepPrediction.calibrationCounts;
          this.ssvepLastSavedArchive=this.ssvepPrediction.calibrationSessionId;
          await this.listSsvepCalibrations();
          if(this.ssvepHistoryOpen)await this.ssvepLoadHistory();
        }
      } finally {this.ssvepTrialActive=false;}
    },
    async ssvepLoadHistory() {
      if(!this.ssvepLastSavedArchive)return;
      try{const r=await this.ssvepArchiveCall('trials',{sessionId:this.ssvepLastSavedArchive});this.ssvepTrialHistory=r.trials;}
      catch(e){this.ssvepArchiveMessage=this.formatError(e);}
    },
    async ssvepExcludeTrial(id) {
      if(this.ssvepBusy || this.ssvepArchiveBusy || this.ssvepGuided)return;
      this.ssvepArchiveBusy=true;
      try{
        const r=await this.ssvepArchiveCall('exclude',{sessionId:this.ssvepLastSavedArchive,excludeTrialId:id,
          freqs:this.parseFreqs(this.ssvepFreqsInput),window_time:Number(this.ssvepWindowTime),
          channels:this.ssvepChannels.split(',').map(s=>s.trim()).filter(Boolean),
          refreshRate:Number(this.ssvepRefreshRate),stimulusLayout:this.ssvepLayout()});
        this.ssvepCalibrationCounts=r.counts;this.ssvepPrediction=null;this.ssvepArchiveMessage='已排除此试次';
        await this.ssvepLoadHistory();await this.listSsvepCalibrations();
      }catch(e){this.ssvepArchiveMessage=this.formatError(e);}
      finally{this.ssvepArchiveBusy=false;}
    },
    async ssvepUndoLast() {
      if (!this.ssvepLastSavedArchive || this.ssvepBusy) return;
      this.ssvepArchiveBusy=true;
      try {
        const r=await this.ssvepArchiveCall('undo',{sessionId:this.ssvepLastSavedArchive,
          freqs:this.parseFreqs(this.ssvepFreqsInput), window_time:Number(this.ssvepWindowTime),
          channels:this.ssvepChannels.split(',').map(s=>s.trim()).filter(Boolean),
          refreshRate:Number(this.ssvepRefreshRate),stimulusLayout:this.ssvepLayout()});
        this.ssvepCalibrationCounts=r.counts;this.ssvepPrediction=null;this.ssvepLastSavedArchive='';
        this.ssvepArchiveMessage='已排除上次';await this.listSsvepCalibrations();
      } catch(e) {this.ssvepArchiveMessage=this.formatError(e);}
      finally {this.ssvepArchiveBusy=false;}
    },
    async ssvepGuidedCalibration() {
      if(this.ssvepGuided || !this.pyStreaming) return;
      if(!this.ssvepSessionName && !(await this.resetSsvepCalibration()))return;
      this.ssvepCalibrationPresentation='dual';
      const plan=Array.from({length:16},(_,i)=>i<8?'A':'B');
      for(let i=plan.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[plan[i],plan[j]]=[plan[j],plan[i]];}
      this.ssvepGuided=true;this.ssvepGuidedIndex=0;this.ssvepCalibrationLabel=plan[0];
      await this.openSsvepStimulus();
      try {
        const started=performance.now();
        while(this.ssvepStimulusOpen && !this.ssvepMeasuredFps && performance.now()-started<5000) await new Promise(r=>setTimeout(r,100));
        for (const label of plan) {
          if(!this.ssvepStimulusOpen || !this.ssvepGuided || this.ssvepTimingError || !this.ssvepMeasuredFps) break;
          this.ssvepCalibrationLabel=label;this.ssvepPrediction=null;this.ssvepGuidedIndex++;await this.$nextTick();await this.collectionEvent('SSVEP_CUE',{target:label,duration_s:2});
          await new Promise(r=>setTimeout(r,2000));
          if(!this.ssvepStimulusOpen || !this.ssvepGuided) break;
          await this.runSsvepStimulusTrial();
          if(!this.ssvepPrediction?.updated) break;
        }
      } finally {this.ssvepGuided=false;this.ssvepTrialActive=false;}
    },
    closeSsvepStimulus() {
      const wasOpen = this.ssvepStimulusOpen;
      this.ssvepGuided=false;this.ssvepTrialActive=false;this.ssvepHistoryOpen=false;
      this.ssvepContinuous = false; this.ssvepContinuousGeneration++; this.ssvepPrediction = null;
      this.ssvepStimulusOpen = false;
      if (typeof window !== 'undefined') window.removeEventListener('resize',this.ssvepGeometryChanged);
      cancelAnimationFrame(this.ssvepAnimation);
      if(wasOpen){this.collectionEvent('SSVEP_SCREEN_OFFSET',{timingError:this.ssvepTimingError}).catch(()=>{});}
      if (wasOpen && this.ssvepBusy && this.hasBridge) {
        this.ssvepArchiveCall('cancel').catch(e => { this.ssvepArchiveMessage = this.formatError(e); });
      }
      if(wasOpen)return this.finishCollection('ssvep',this.ssvepTimingError||!this.pyStreaming?'interrupted':'completed',{calibrationCounts:this.ssvepCalibrationCounts,timing:this.ssvepTimingStats}).catch(e=>{this.ssvepResultText=e.message;});
    },
  },
};
