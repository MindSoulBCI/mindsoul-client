import {modelChannelCoverage} from './model-channel-coverage.js';
import {AffectCognitionCollection} from './affect-cognition-collection.js';
import {IntentGallery} from './intent-gallery.js';
import {ResearchCollection} from './research-collection.js';
import {collectionLifecycleMixin} from './collection-lifecycle.js';
import { RobotParadigms } from './robot-paradigms.js';
import { taskIntegrationMixin } from './task-catalog.js';
import {gazeKeyboardMixin} from './gaze-keyboard.js';
import { boruienDefaults, applyBoruienPreset } from './boruien-settings.js';
import { attentionMixin } from './attention-mixin.js';
import { LIVE_WINDOW_SECONDS, LIVE_HISTORY_SECONDS, sweepWindow, sweepBounds, snapshotSweep } from './live-sweep.js';
import {textKeyboardMixin} from './text-keyboard.js';
import { decodeDisplayFrame } from './raw-display.js';
import { suggestDisplayRange, appendTimedDisplayFrame, finiteMedian } from './display-layout.js';
import { huirenDefaults } from './huiren-device.js';
import { isHardwareProfile, acceptsHardwareFrame, LIVE_SOURCE_MISMATCH_MESSAGE } from './live-source.js';
import { huirenMixin } from './huiren-device.js';
import { FmriWorkspace } from './fmri-workspace.js';
import { ModelWorkspace } from './model-workspace.js';
import { deviceRecoveryMixin } from './device-recovery.js';
import { withDeadline, applyRecordingState, beginRecordingCommand, confirmRecordingCommand } from './async-control.js';
import { PageSelect } from './page-select.js';
import { recordingSegmentsMixin } from './recording-segments.js';
import { workflowMixin } from './workflow.js';
import { replayDeviceMixin } from './replay-device.js';
import { miWorkbenchMixin } from './mi-workbench.js';
import { contactMapNodes, contactUnmapped, contactIsReady, contactAllUnknown, contactReadMessage } from './contact-quality.js';
import {
  appendWaveformFrame,
  createWaveformBuffer,
  DEFAULT_LABELS,
  hitTestWaveformChannel,
  renderWaveform,
} from './waveform.js';
import { ssvepCalibrationMixin } from './ssvep-calibration.js';
import { displayBuffer, markerCsv, sampleCsv } from './eeg-tools.js';
import { parseOfflineEegFile } from './offline-eeg.js';
import { extractAuthBootstrap } from './auth.js';
import { DEFAULT_BACKEND_BASE_URL } from './config.js';
import {
  applyPyProtocolMessage,
  DEVICE_PROFILE_CHOICES,
  synchronizeDeviceConfiguration,
  clearLogs,
  createInitialState,
  summarizePyConnection,
  summarizeXrConnection,
  switchTab,
} from './app-state.js';
const { createApp, nextTick, markRaw } = Vue;

const DEBUG_LOG_INTERVAL_MS = 10000;
const debugLogTimestamps = new Map();
const BORUIEN_LABELS = 'FP2,AFZ,F4,F8,FCZ,FC4,FT8,CZ,T7,C3,FT7,FC3,F7,F3,FZ,FP1,O2,A2,P8,P4,TP8,CP4,T8,C4,CP3,TP7,PZ,P3,P7,A1,OZ,O1';
const NEURACLE_PONY_LABELS = Array.from({length:32}, (_, i) => `CH${String(i+1).padStart(2, '0')}`).join(',');

function shouldLogDebug(key) {
  const now = Date.now();
  const last = debugLogTimestamps.get(key) ?? 0;
  if (now - last < DEBUG_LOG_INTERVAL_MS) {
    return false;
  }
  debugLogTimestamps.set(key, now);
  return true;
}

function shouldAddUiLog(title) {
  if (title === '/bci/eeg/raw') return false;
  if (title !== '/bci/eeg/push' && title !== '/bci/eeg/preview') {
    return true;
  }
  return shouldLogDebug(`uiLog:${title}`);
}

function createSessionId(prefix) {
  return prefix + '-' + Date.now();
}

createApp({
  components: { AffectCognitionCollection, IntentGallery, ResearchCollection, RobotParadigms, PageSelect, ModelWorkspace, FmriWorkspace },
  mixins: [collectionLifecycleMixin, taskIntegrationMixin, gazeKeyboardMixin, textKeyboardMixin, attentionMixin, huirenMixin, deviceRecoveryMixin, ssvepCalibrationMixin, miWorkbenchMixin, replayDeviceMixin, workflowMixin, recordingSegmentsMixin],
  data() {
    const tauriGlobal = window.__TAURI__;
    const hasBridge =
      tauriGlobal &&
      tauriGlobal.core &&
      typeof tauriGlobal.core.invoke === 'function' &&
      tauriGlobal.event &&
      typeof tauriGlobal.event.listen === 'function';

    const authBootstrap = extractAuthBootstrap();
    const bootstrapDoctorId = Number(authBootstrap?.userId);

    return {
      ...createInitialState(),
      tabs: [
        { key: 'eeg', index: '01', label: '脑电监测' },
        { key: 'paradigm', index: '02', label: '脑机任务' },
        { key: 'xr', index: '03', label: 'XR' },
        { key: 'files', index: '04', label: '文件' },
        { key: 'logs', index: '05', label: '日志' },
      ],
      tauriGlobal: tauriGlobal ? markRaw(tauriGlobal) : null,
      hasBridge,
      runtimeStatus: hasBridge ? 'Tauri WebView' : '外部浏览器',
      bridgeStatus: hasBridge ? '已连接本地协议桥' : '未接入本地能力',
      authBootstrap,
      devices: [],
      selectedDeviceId: '',
      doctorId: Number.isFinite(bootstrapDoctorId) ? bootstrapDoctorId : null,
      backendDeviceUserId: null,
      backendBaseUrl: authBootstrap?.backendBaseUrl || DEFAULT_BACKEND_BASE_URL,
      backendAuthToken: authBootstrap?.token || '',
      backendRefreshToken: authBootstrap?.refreshToken || '',
      checkingToken: false,
      tokenCheckResult: null,
      userInfo: null,
      xrSnapshot: null,
      xrResultText: '',
      streamResultText: '',
      deviceProfiles: DEVICE_PROFILE_CHOICES.map(p => ({ ...p })),
      deviceProfilesReady: false, deviceProfilesLoading: false, deviceProfilesRetryTimer: null, deviceProfilesRetries: 0,
      deviceSelectionDirty: false, deviceConfigHydrated: false,
      selectedEegProfileId: localStorage.getItem('bci.eeg.profile') || 'boruien_eeg32pro',
      deviceConfigBusy: false,
      deviceConfigMessage: '',
      boruienSettings: boruienDefaults(BORUIEN_LABELS),
      boruienPreset: 'big',
      neuracleSettings: {
        host: localStorage.getItem('bci.pony.host') || '127.0.0.1',
        port: Number(localStorage.getItem('bci.pony.port')) || 8712,
        samplingRate: Number(localStorage.getItem('bci.pony.rate')) || 1000,
        channelCount: Number(localStorage.getItem('bci.pony.channels')) || 32,
        channelLabels: localStorage.getItem('bci.pony.labels') || NEURACLE_PONY_LABELS,
        triggerChannel: localStorage.getItem('bci.pony.trigger') !== 'false',
        streamFormat: localStorage.getItem('bci.pony.format') || 'auto',
        autoDetectChannels: localStorage.getItem('bci.pony.autoChannels') !== 'false',
      },
      neusenwSettings: {
        host: localStorage.getItem('bci.neusenw.host') || '127.0.0.1',
        port: Number(localStorage.getItem('bci.neusenw.port')) || 8712,
      },
      waveformRevision: 0,
      protocolUnlisten: null, protocolDisposed: false,
      recordingCommandVersion: 0, recordingConfirmedVersion: 0,
      waveformMeta: '等待 EEG 数据...',
      waveformBuffer: markRaw(createWaveformBuffer(4000)),
      eegWindowSeconds: 10,
      eegDisplayFrozen:false, eegReviewPage:null, eegFrozenSweep:null, eegComparePrevious:true,
      contactResumeMonitor:false, contactTransitionBusy:false, initialRangePending:true,
      eegSensitivity: 100, eegCenterSignal:true, eegLaneHeight:36, acquisitionGapCount:0, lastRawDisplayEnd:null, signalDiagnosticBusy:false, signalDiagnosticMessage:'',
      eegChannelGroup: 'clinical',
      eegFrameRate: 0,
      eegPacketLoss: 0,
      eegClippedChannels: 0,
      eegLastSeq: null,
      eegLastFrameAt: 0,
      eegFrameIntervals: [],
      eegDataMode: 'live',
      eegDisplayFilter: '0.5-40', eegNotch: 50, exportStatus: '', exportBusy: false,
      displayFilterMessage: '', liveDisplayFilterApplied: null, liveDisplayNotchApplied: null,
      liveWaveformBuffer: markRaw(createWaveformBuffer(4000)), liveSessionId: createSessionId('live'),
      rawMonitorSeen: false, liveElapsedSeconds: 0, markerBusy: false,
      recordingMarkerCount: 0,
      offlineFileName: '', offlineSourceFile: null,
      offlineDuration: 0,
      offlineCursorSeconds: 0,
      offlinePlaying: false,
      offlinePlaybackTimer: null,
      offlineChannels: [],
      offlineLabels: [],
      offlineSamplingRate: 0,
      offlineError: '',
      eegFocusedChannel: null,
      eegDragging: false,
      eegDragStartX: 0,
      eegDragStartCursor: 0,
      eegMarkers: [],
      eegMarkerLabel: '事件',
      isRecording: false,
      recordingFilePath: '',
      recordingStartTime: null,
      recordingBusy: false, recordingOperation: '', recordingUnknown: false, recordingConfirmedAt: 0,
      recordingRecoveryTimer: null, recordingStatusBusy: false, waveformObserver: null,
      contactScope: 'all',
      contactTargets: 'C3,CZ,C4',
      contactEarReference: false,
      contactQuietConfirmed: false,
      contactPolicyBusy: false,
      contactPolicyApplied: false,
      contactStableReadings: 0,
      diagnosticPreview: false,
      contactOverrideEnabled: false, contactOverrideConfirmedAt: 0,
      contactOverrideAcknowledged: false, contactOverrideBusy: false,
      pySdkPendingOperation: false,
      pyContactReadFaulted: false,
      impedanceDiagnostics: null,
      contactNow: Date.now(),
      externalContactVerified: false,
      externalContactChecked: false,
      ponyModeExited: false,
      impedanceOpen: false,
      impedanceBusy: false,
      impedanceChannels: [],
      impedanceSummary: { total: 0, good: 0, acceptable: 0, poor: 0, unknown: 0, passed: false },
      impedanceUpdatedAt: 0,
      impedanceMessage: '',
      impedanceAutoTimer: null,
      lastWaveRenderAt: 0,
      waveRenderPending: false,
      miTrainingSessionId: createSessionId('mi-train'),
      miTrainingName: 'left-right-foot',
      miTrainingResultText: '等待 MI 训练...',
      miPredictSessionId: createSessionId('mi-predict'),
      miWindowTime: 4.0,
      miActualTarget: '',
      miPredictResultText: '等待 MI prepare / classify...',
      ssvepEngine: 'project1_online_tdca',
      ssvepChannels: 'O1,OZ,O2',
      ssvepMinMargin: 0.15,
      ssvepMinScore: 0.1,
      ssvepCalibrationLabel: '',
      ssvepBusy: false,
      ssvepFreqsInput: '12, 15',
      ssvepWindowTime: 3.0,
      ssvepActualTarget: '',
      ssvepResultText: '待分类',
      uploadingLogs: false,
      logUploadResultText: '等待日志上报...',
    };
  },
  computed: {
    canConnect() {
      return this.hasBridge && Boolean(this.selectedDevice);
    },
    selectedDevice() {
      return this.devices.find((device) => device.deviceId === this.selectedDeviceId) || null;
    },
    xrConnectionSummary() {
      return summarizeXrConnection({
        xrDevice: this.xrDevice,
        xrSessionState: this.xrSessionState,
      });
    },
    pyConnectionSummary() {
      return summarizePyConnection(this);
    },
    canManagePyDevice() {
      return this.hasBridge;
    },
    uiDeviceName() { return this.isReplayDevice ? '离线回放' : this.pyDeviceName || this.selectedEegProfile?.model || '—'; },
    selectedEegProfile() {
      return this.deviceProfiles.find(profile => profile.id === this.selectedEegProfileId) || null;
    },
    deviceConfigLocked() {
      return this.deviceConfigBusy || this.isRecording || ['connecting', 'connected', 'streaming'].includes(this.pyDeviceStatus);
    },
    isNeusenW(){return this.selectedEegProfileId === 'neuracle_neusenw';},
    isExternalNeuracle(){return this.isNeusenW||this.selectedEegProfileId==='neuracle_w3_parrot32';},
    neusenwCoverage(){
      return this.isNeusenW&&this.pyStreaming&&this.pyDataSource==='neuracle_neusenw'?
        modelChannelCoverage(this.liveWaveformBuffer?.labels):[];
    },
    impedanceRequired() {
      return ['boruien_eeg32pro', 'neuracle_w3_parrot32', 'neuracle_neusenw', 'offline_replay', 'huiren_eegpro32'].includes(this.pyDeviceProfileId || this.selectedEegProfileId);
    },
    impedancePassed() {
      if (this.diagnosticPreview) return false;
      if (!this.impedanceRequired) return true;
      if ((this.pyDeviceProfileId || this.selectedEegProfileId) === 'huiren_eegpro32') return !!this.impedanceSummary?.passed && !this.huirenBusy;
      if (['neuracle_w3_parrot32','neuracle_neusenw'].includes(this.pyDeviceProfileId || this.selectedEegProfileId)) return this.externalContactVerified;
      return this.contactPolicyApplied && contactIsReady(this.impedanceSummary, this.impedanceUpdatedAt, this.contactNow, this.contactCollectionActive);
    },
    contactGateReady() { return true; },
    canOpenContact() {
      return this.hasBridge && this.pyConnected && !this.isRecording && !this.recordingUnknown && !this.recordingBusy &&
        !this.miWB?.active && !this.legacyMiActive && !this.miOnline && !this.ssvepContinuous && !this.ssvepStimulusOpen &&
        !this.streamBusy && !this.workflowBusy && !this.huirenBusy && !this.contactPolicyBusy && !this.impedanceBusy && !this.contactTransitionBusy;
    },
    liveSweepFrame() {
      void this.waveformRevision;
      return this.eegFrozenSweep || sweepWindow(this.liveWaveformBuffer, this.eegReviewPage);
    },
    canReviewPrevious() {
      const b=sweepBounds(this.liveWaveformBuffer);return !!this.liveWaveformBuffer.channels.length && this.liveSweepFrame.page>b.earliest;
    },
    canReviewNext() { return this.eegReviewPage!=null && this.liveSweepFrame.page<sweepBounds(this.liveWaveformBuffer).latest; },
    liveSweepLabel() {
      const frame=this.liveSweepFrame;
      const time=v=>`${String(Math.floor(v/60)).padStart(2,'0')}:${String(v%60).padStart(2,'0')}`;
      return `${time(frame.startSeconds)}–${time(frame.endSeconds)}`;
    },
    displayFilterSamplingRate() { return this.eegDataMode === 'offline' ? this.offlineSamplingRate : this.pySamplingRate; },
    canBypassContact() {
      const ponyReady = !this.isExternalNeuracle || this.ponyModeExited;
      return this.hasBridge && this.pyConnected && this.contactOverrideAcknowledged && ponyReady &&
        !this.contactCollectionActive && !this.impedanceBusy && !this.contactPolicyBusy && !this.contactOverrideBusy &&
        !this.pySdkPendingOperation && !this.pyContactReadFaulted;
    },
    contactCollectionActive() { return this.pyStreaming || this.isRecording || this.streamBusy || this.miWB.active || this.legacyMiActive; },
    contactDisplayChannels() {
      if(this.isHuiren&&!this.impedanceChannels.length)return this.huirenMappedChannels.map(c=>({channel:c.position,hardwareChannel:c.channel,level:'unknown',required:true,value:null,unit:'kΩ'}));
      if (this.impedanceChannels.length) return this.impedanceChannels;
      const labels = this.isReplayDevice ? (this.replayContactChannels.length ? this.replayContactChannels : BORUIEN_LABELS.split(','))
        : this.selectedEegProfileId === 'huiren_eegpro32' ? this.huirenSettings.channelLabels.split(',') : this.selectedEegProfileId === 'neuracle_w3_parrot32' ? this.neuracleSettings.channelLabels.split(',') : this.isNeusenW ? (this.liveWaveformBuffer?.labels || []) : this.boruienSettings.channelLabels.split(',');
      return labels.map(channel => ({channel:channel.trim(), level:'unknown', required:true, value:null}));
    },
    contactMapNodes() { return contactMapNodes(this.contactDisplayChannels, this.selectedEegProfileId, true); },
    contactUnmapped() { return contactUnmapped(this.contactDisplayChannels, this.selectedEegProfileId); },
    canStartPyStream() {
      if (!this.hasBridge) return false;
      return (!this.isHuiren || this.huirenMappedChannels.length>0) && this.pyDeviceStatus === 'connected' && !this.impedanceOpen && !this.impedanceBusy && !this.streamBusy && !this.workflowBusy && !this.contactPolicyBusy && !this.contactOverrideBusy;
    },
    canStopPyStream() {
      if (!this.hasBridge) return false;
      return this.pyDeviceStatus === 'streaming';
    },
    canStartRecording() {
      if (!this.hasBridge) return false;
      return !this.diagnosticPreview && !this.isRecording && !this.recordingBusy && !this.recordingUnknown && this.pyDeviceStatus === 'streaming';
    },
    canStartDiagnosticPreview() {
      return this.hasBridge && this.selectedEegProfileId === 'boruien_eeg32pro' && this.pyDeviceStatus === 'connected' &&
        this.contactPolicyApplied && this.contactQuietConfirmed && contactAllUnknown(this.impedanceSummary) &&
        !this.contactCollectionActive && !this.impedanceBusy && !this.contactPolicyBusy && !this.workflowBusy &&
        !this.pySdkPendingOperation && !this.pyContactReadFaulted;
    },
    canStopRecording() {
      if (!this.hasBridge) return false;
      return (this.isRecording || this.recordingUnknown) && !this.recordingBusy;
    },
    impedanceStatusText() {
      if (this.diagnosticPreview) return '接触质量未确认 · 仅连接诊断';
      if (this.contactOverrideEnabled && !this.impedancePassed) return '未通过/未确认 · 已确认风险继续';
      if (this.isHuiren) return this.huirenBusy ? '正在检测' : this.impedanceSummary?.passed ? '已达标' : this.impedanceUpdatedAt?'未达标':'未检测';
      if (this.isExternalNeuracle) return this.externalContactVerified ? '已记录厂家检查' : '未检测';
      if (!this.impedanceUpdatedAt) return '未检测';
      if (this.contactCollectionActive) return this.impedanceSummary.passed?'已通过':'未通过';
      if (!this.impedanceUpdatedAt) return '未检测';
      if (!this.contactPolicyApplied) return '待确认';
      if (this.contactNow - this.impedanceUpdatedAt > 15000) return '需重检';
      if (this.impedanceSummary.passed) return `关注通道已达标 · ${this.impedanceSummary.requiredTotal}`;
      if (contactAllUnknown(this.impedanceSummary)) return '检测结果不可用 · 已停止自动检测';
      return `稳定检测 ${this.contactStableReadings}/3 · 关注通道红色 ${this.impedanceSummary.requiredPoor || 0} · 未知 ${this.impedanceSummary.requiredUnknown || 0}`;
    },
    recordingStatusText() {
      if (this.recordingBusy) return this.recordingOperation === 'start' ? '正在启动' : '正在保存';
      if (this.recordingUnknown) return '待确认';
      if (this.isRecording) {
        return '录制中...';
      }
      return '未录制';
    },
    eegSourceLabel() {
      if (this.eegDataMode === 'offline') return '文件';
      if (this.isReplayDevice) return '回放';
      const sdkIdentity = `${this.pySdkVersion || ''} ${this.pySdkPath || ''}`.toLowerCase();
      if (this.pyDataSource === 'simulator' || !this.hasBridge || sdkIdentity.includes('simulator') || sdkIdentity.includes('eeg_simulator')) {
        return '模拟';
      }
      if (this.pyDataSource && acceptsHardwareFrame(this.selectedEegProfileId,{dataSource:this.pyDataSource})) return '实时';
      if (!sdkIdentity.trim()) return '来源待确认';
      return '实时';
    },
    eegSourceClass() {
      if (this.eegDataMode === 'offline') return 'source-offline';
      if (this.isReplayDevice) return 'source-sim';
      if (this.eegSourceLabel === '模拟') return 'source-sim';
      return this.eegSourceLabel === '实时' ? 'source-device' : 'source-unknown';
    },
    eegChannelIndices() {
      void this.waveformRevision;
      const channels = this.waveformBuffer.channels;
      const count = channels.length || this.pyChannelCount || 32;
      const labels = Array.from({ length: count }, (_, index) =>
        String(this.waveformBuffer.labels?.[index] || `CH${index + 1}`).toUpperCase());
      const selectBy = predicate => labels.map((label, index) => predicate(label) ? index : -1).filter(index => index >= 0);
      const clinicalOrder = ['FP1','FP2','FZ','F3','F4','F7','F8','C3','CZ','C4','P3','PZ','P4','P7','P8','O1','OZ','O2'];
      const clinical = clinicalOrder.map(label => labels.indexOf(label)).filter(index => index >= 0);
      const groups = {
        clinical: clinical.length ? clinical : Array.from({ length: Math.min(count, 17) }, (_, index) => index),
        frontal: selectBy(label => /^(FP|AF|F|FC)/.test(label)),
        motor: selectBy(label => /^(FC|C|CP)/.test(label)),
        occipital: selectBy(label => /^(P|PO|O)/.test(label)),
        all: Array.from({ length: count }, (_, index) => index),
      };
      const selected = groups[this.eegChannelGroup] || groups.clinical;
      return (selected.length ? selected : groups.all).filter(index => !channels.length || channels[index]);
    },
    eegFocusedLabel() {
      void this.waveformRevision;
      return Number.isInteger(this.eegFocusedChannel)
        ? (this.waveformBuffer.labels?.[this.eegFocusedChannel] || `CH${this.eegFocusedChannel + 1}`)
        : '全部通道';
    },
    visibleMarkers() {
      return this.eegMarkers.filter(marker => marker.file === (this.eegDataMode === 'offline' ? this.offlineFileName : this.liveSessionId));
    },
    tokenCheckLabel() {
      if (this.checkingToken) return '验证中…';
      if (this.tokenCheckResult === true) return '有效';
      if (this.tokenCheckResult === false) return '无效';
      return '未验证';
    },
  },
  mounted() {
    switchTab(this, new URL(window.location.href).searchParams.get('tab') || 'eeg');
    this.renderWave();
    window.addEventListener('resize', this.renderWave);
    this.waveformObserver = new ResizeObserver(() => this.renderWave());
    this.waveformObserver.observe(document.querySelector('.app-shell'));
    this.recordingRecoveryTimer = setInterval(() => {
      if (this.hasBridge && this.recordingUnknown && !this.recordingBusy) this.getRecordingStatus();
    }, 2000);

    if (!this.hasBridge) {
      this.addLog('system', '当前为网页预览；MI 正式训练需要桌面本地协议桥。');
      return;
    }

    if (this.backendAuthToken) this.checkToken();
    this.loadDeviceProfiles();
    this.tauriGlobal.event
      .listen('protocol_message', (event) => {
        this.handleProtocolMessage(event.payload);
      })
      .then(unlisten => { if (this.protocolDisposed) unlisten(); else this.protocolUnlisten = unlisten; })
      .catch((error) => {
        this.addLog('system', '事件订阅失败: ' + this.formatError(error));
      });
  },
  watch: {
    pyCapabilities(value) { if (!value.vendorAlgorithms && this.ssvepEngine === 'sdk') this.ssvepEngine = 'project1_online_tdca'; },
    activeTab(value) {
      if (value !== 'paradigm') { if(this.textTaskRunning)this.textTaskStop('离开任务页面'); if(this.attentionRunning)this.attentionStop(); this.closeSsvepStimulus(); if (this.miWB.active && !this.miWB.paused) this.miPause('离开任务页面'); this.miStopOnline(); this.miPractice = false; }
      nextTick(() => this.renderWave());
    },
  },
  beforeUnmount() {
    this.closeSsvepStimulus();
    this.protocolDisposed = true; this.protocolUnlisten?.();
    window.removeEventListener('resize', this.renderWave);
    this.waveformObserver?.disconnect(); clearInterval(this.recordingRecoveryTimer);
    this.stopImpedanceMonitor();
    this.stopOfflinePlayback();
    clearTimeout(this.deviceProfilesRetryTimer);
  },
  methods: {
    changeBoruienPreset() {
      this.boruienSettings = applyBoruienPreset(this.boruienSettings, this.boruienPreset);
      this.deviceSelectionDirty = true;
    },
    resetBoruienSettings() {
      this.boruienSettings = boruienDefaults(BORUIEN_LABELS); this.boruienPreset = 'big'; this.deviceSelectionDirty = true;
    },
    deviceConfigPayload() {
      if (this.selectedEegProfileId === 'offline_replay') return { ...this.replaySettings };
      if (this.isNeusenW) return { ...this.neusenwSettings };
      const source = this.selectedEegProfileId === 'neuracle_w3_parrot32'
        ? this.neuracleSettings
        : this.selectedEegProfileId === 'huiren_eegpro32' ? this.huirenSettings : this.boruienSettings;
      const settings=this.selectedEegProfileId==='huiren_eegpro32'?{...huirenDefaults(),serialPort:source.serialPort,channelMap:source.channelMap,channelLabels:source.channelLabels}:source;
      return {
        ...settings,
        channelLabels: String(source.channelLabels || '')
          .replaceAll('，', ',')
          .split(',')
          .map(label => label.trim())
          .filter(Boolean),
      };
    },
    async loadDeviceProfiles() {
      if (!this.hasBridge || this.deviceProfilesLoading) return false;
      clearTimeout(this.deviceProfilesRetryTimer);
      this.deviceProfilesLoading = true;
      try {
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/device/profiles', {}),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '读取设备配置失败');
        const profiles = response.payload?.profiles;
        if (!Array.isArray(profiles) || !profiles.length) throw new Error('设备列表尚未就绪');
        this.deviceProfiles = profiles;
        this.deviceProfilesReady = true;
        this.deviceProfilesRetries = 0;
        synchronizeDeviceConfiguration(this, response.payload);
        this.deviceConfigMessage = '' + (this.selectedEegProfile?.model || this.selectedEegProfileId);
        await this.refreshPyStatus(false);
        return true;
      } catch (error) {
        this.deviceProfilesReady = false;
        this.deviceProfilesRetries++;
        this.deviceConfigMessage = '本地服务尚未就绪：' + this.formatError(error) + '。可点击“重新加载设备列表”。';
        if (this.deviceProfilesRetries < 8) this.deviceProfilesRetryTimer = setTimeout(() => this.loadDeviceProfiles(), 1500);
        return false;
      } finally { this.deviceProfilesLoading = false; }
    },
    onEegProfileChanged() {
      this.deviceSelectionDirty = true;
      localStorage.setItem('bci.eeg.profile', this.selectedEegProfileId);
      this.eegDisplayFilter = '0.5-40'; this.eegNotch = 50;
      this.liveDisplayFilterApplied = null; this.liveDisplayNotchApplied = null;
      this.resetImpedanceState();
      this.deviceConfigMessage = '';
    },
    async applyDeviceConfiguration() {
      if (!this.hasBridge || this.deviceConfigBusy) return false;
      this.deviceConfigBusy = true;
      this.deviceConfigMessage = '连接准备中…';
      try {
        const config = this.deviceConfigPayload();
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/device/configure', {
            profileId: this.selectedEegProfileId,
            config,
          }),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '应用配置失败');
        this.deviceSelectionDirty = false;
        applyPyProtocolMessage(this, response);
        localStorage.setItem('bci.eeg.profile', this.selectedEegProfileId);
        if(this.selectedEegProfileId==='huiren_eegpro32')localStorage.setItem('bci.huiren.settings',JSON.stringify(this.huirenSettings));
        if (this.isNeusenW) {
          localStorage.setItem('bci.neusenw.host', config.host);
          localStorage.setItem('bci.neusenw.port', String(config.port));
        }
        if (this.selectedEegProfileId === 'neuracle_w3_parrot32') {
          localStorage.setItem('bci.pony.host', String(config.host));
          localStorage.setItem('bci.pony.port', String(config.port));
          localStorage.setItem('bci.pony.rate', String(config.samplingRate));
          localStorage.setItem('bci.pony.channels', String(config.channelCount));
          localStorage.setItem('bci.pony.labels', config.channelLabels.join(','));
          localStorage.setItem('bci.pony.format', config.streamFormat || 'auto');
          localStorage.setItem('bci.pony.autoChannels', String(config.autoDetectChannels));
          localStorage.setItem('bci.pony.trigger', String(config.triggerChannel));
        }
        this.replayState = response.payload?.replay || null;
        this.liveWaveformBuffer = markRaw(createWaveformBuffer(4000));
        this.liveSessionId = createSessionId('live');
        this.liveElapsedSeconds = 0;
        this.rawMonitorSeen = false; this.eegLastSeq = null; this.eegLastFrameAt = 0;
        this.eegDisplayFilter = '0.5-40'; this.eegNotch = 50;
        this.displayFilterMessage = '';
        this.resetImpedanceState();
        this.deviceConfigMessage = `${response.payload?.deviceName || this.selectedEegProfile?.model || this.selectedEegProfileId}`;
        return true;
      } catch (error) {
        this.deviceConfigMessage = '配置无效：' + this.formatError(error);
        return false;
      } finally {
        this.deviceConfigBusy = false;
      }
    },
    selectTab(tabKey) {
      switchTab(this, tabKey);
      if (tabKey === 'eeg') {
        nextTick(() => {
          this.renderWave();
        });
      }
    },
    async ensureToken() {
      if (!this.backendAuthToken) {
        this.forceLogout('无 Token');
        return null;
      }
      try {
        const newSession = await this.tauriGlobal.core.invoke('ensure_auth_token', {
          token: this.backendAuthToken,
          refreshToken: this.backendRefreshToken || null,
          backendBaseUrl: this.backendBaseUrl || undefined,
        });
        this.backendAuthToken = newSession.token;
        this.backendRefreshToken = newSession.refreshToken || this.backendRefreshToken;
        return newSession.token;
      } catch (err) {
        this.forceLogout('Token 不可用 — ' + (err.message || err));
        return null;
      }
    },
    forceLogout(reason) {
      this.addLog('auth', reason);
      if (this.hasBridge) {
        this.tauriGlobal.core.invoke('logout_from_mindsoul').catch(function(e) {
          console.error('[BCI Web] logout failed:', e);
        });
      }
    },
    async checkToken() {
      if (this.checkingToken) return;
      if (!this.backendAuthToken) {
        this.tokenCheckResult = false;
        this.userInfo = null;
        this.addLog('token_check', '无 Token 可验证');
        return;
      }
      this.checkingToken = true;
      try {
        const token = await this.ensureToken();
        if (!token) return;
        const userData = await this.tauriGlobal.core.invoke('get_current_user', {
          token: token,
          backendBaseUrl: this.backendBaseUrl || undefined,
        });
        this.tokenCheckResult = true;
        this.userInfo = userData;
        const resolvedDoctorId = Number(userData?.id);
        if (Number.isFinite(resolvedDoctorId) && resolvedDoctorId > 0) {
          this.doctorId = resolvedDoctorId;
        }
        this.addLog('token_check', 'Token 有效 — 用户: ' + (userData.username || userData.id));
      } catch (err) {
        this.tokenCheckResult = false;
        this.userInfo = null;
        this.addLog('token_check', 'Token 无效 — ' + (err.message || err));
      } finally {
        this.checkingToken = false;
      }
    },
    async scanDevices() {
      try {
        const response = await this.tauriGlobal.core.invoke('scan_devices');
        this.devices = Array.isArray(response.devices) ? response.devices : [];
        if (!this.selectedDeviceId && this.devices.length > 0) {
          this.selectedDeviceId = this.devices[0].deviceId;
          this.xrDevice = this.devices[0];
        }
        this.addLog('scan_devices', JSON.stringify(response, null, 2));
      } catch (error) {
        this.addLog('scan_devices', this.formatError(error));
      }
    },
    async connectSelectedDevice() {
      if (!this.selectedDevice) {
        return;
      }

      const token = await this.ensureToken();
      if (!token) return;

      const doctorId = Number(this.doctorId);
      if (!Number.isFinite(doctorId) || doctorId <= 0) {
        this.xrResultText = 'Doctor ID 必须是有效数字';
        this.addLog('connect_device', this.xrResultText);
        return;
      }

      try {
        const snapshot = await this.tauriGlobal.core.invoke('connect_device', {
          device: this.selectedDevice,
          doctorId,
          backendDeviceUserId: this.backendDeviceUserId,
          backendBaseUrl: this.backendBaseUrl || undefined,
          backendAuthToken: token,
        });
        this.xrSnapshot = snapshot;
        this.xrSessionState = snapshot.state || 'IDLE';
        this.xrDevice = this.selectedDevice;
        this.xrResultText = JSON.stringify(snapshot, null, 2);
        this.addLog('connect_device', this.xrResultText);
      } catch (error) {
        this.xrResultText = this.formatError(error);
        this.addLog('connect_device', this.xrResultText);
      }
    },
    async disconnectCurrentDevice() {
      const token = await this.ensureToken();
      if (!token) return;

      try {
        const snapshot = await this.tauriGlobal.core.invoke('disconnect_device', {
          backendBaseUrl: this.backendBaseUrl || undefined,
          backendAuthToken: token,
        });
        this.xrSnapshot = snapshot;
        this.xrSessionState = snapshot.state || 'IDLE';
        this.xrResultText = JSON.stringify(snapshot, null, 2);
        this.addLog('disconnect_device', this.xrResultText);
      } catch (error) {
        this.xrResultText = this.formatError(error);
        this.addLog('disconnect_device', this.xrResultText);
      }
    },
    async pollXrMessages() {
      try {
        const logs = await this.tauriGlobal.core.invoke('poll_vr_messages');
        this.addLog('poll_vr_messages', JSON.stringify(logs, null, 2));
      } catch (error) {
        this.addLog('poll_vr_messages', this.formatError(error));
      }
    },
    async pingCore() {
      await this.requestProtocol('core', '/sys/ping', {}, (text) => {
        this.xrResultText = text;
      });
    },
    async startMiTraining() {
      if (this.diagnosticPreview) { this.miTrainingResultText = '请停止连接诊断并完成接触检测后再训练'; return; }
      if (!this.hasBridge || !this.pyStreaming || this.legacyMiActive || this.legacyMiBusy || this.miWB.active || this.isReplayDevice) return;
      this.legacyMiBusy = true; this.legacyMarkerEvents = [];
      try {
        await this.requestProtocol('core','/web/mi/training/start', {
          sessionId:this.miTrainingSessionId, trainingName:this.miTrainingName,
        }, text => { this.miTrainingResultText=text; });
      } finally { this.legacyMiBusy=false; }
    },
    async stopMiTraining() {
      if (!this.legacyMiActive || this.legacyMiBusy) return;
      this.legacyMiBusy=true;
      clearInterval(this.legacyCueTimer); this.legacyCue=''; this.legacyCueRemaining=0;
      try {
        await this.requestProtocol('core','/web/mi/training/stop', {
          sessionId:this.miTrainingSessionId,trainingName:this.miTrainingName,reason:'normal_complete',
        }, text => { this.miTrainingResultText=text; });
        // Local BDF is closed before upload. An upload failure must not leave
        // UI claiming an active recorder or block return to the device step.
        const status=await this.tauriGlobal.core.invoke('get_recording_status');
        this.legacyMiActive=(status.activeTrainingSessions || []).includes(this.miTrainingSessionId);
      } catch(e) { this.miTrainingResultText=this.formatError(e); }
      finally { this.legacyMiBusy=false; }
    },
    async reportMiMarker(markerType) {
      if (!this.pyStreaming || !this.legacyMiActive || this.legacyMiBusy || this.legacyCueRemaining) return;
      const now=Date.now();
      this.legacyMiBusy=true;
      this.legacyCue=({left:'想象左手',right:'想象右手',foot:'想象双脚'})[markerType];
      this.legacyCueRemaining=4;
      clearInterval(this.legacyCueTimer);
      this.legacyCueTimer=setInterval(()=>{
        if(--this.legacyCueRemaining<=0){clearInterval(this.legacyCueTimer);this.legacyCue='';this.legacyCueRemaining=0;}
      },1000);
      try {
        const response=await this.requestProtocol('core','/web/marker/report', {
          markerId:'marker-'+now,markerType,markerAt:now,trigger:'web',paradigm:'mi',
          phase:'imagery',durationMs:4000,trialId:'manual-'+now,
        },text=>{this.miTrainingResultText=text;});
        if(response?.payload?.recordingWritten===true) this.legacyMarkerEvents.push({time:this.liveElapsedSeconds,label:markerType,color:'#0284c7'});
        else {clearInterval(this.legacyCueTimer);this.legacyCue='';this.legacyCueRemaining=0;}
      } finally {this.legacyMiBusy=false;}
    },
    async prepareMi() {
      if (!this.pyStreaming || this.legacyMiBusy || this.isReplayDevice) return;
      this.legacyMiBusy=true;
      try { await this.requestProtocol('core','/web/mi/prepare',{sessionId:this.miPredictSessionId},text=>{this.miPredictResultText=text;}); }
      finally {this.legacyMiBusy=false;}
    },
    async classifyMi() {
      if (!this.pyStreaming || this.legacyMiBusy || this.isReplayDevice) return;
      this.legacyMiBusy=true;
      try { await this.requestProtocol('core','/web/mi/classify',{
        sessionId:this.miPredictSessionId,windowTime:Number(this.miWindowTime),actualTarget:String(this.miActualTarget).trim(),allowSimulation:false,
      },text=>{this.miPredictResultText=text;}); }
      finally {this.legacyMiBusy=false;}
    },
    async classifySsvep({keepResult = false} = {}) {
      if (this.diagnosticPreview) { this.ssvepResultText = '请停止连接诊断并完成接触检测后再校准或预测'; return; }
      if (this.ssvepBusy) return;
      if (this.ssvepEngine === 'sdk' && !this.pyCapabilities.vendorAlgorithms) { this.ssvepResultText = '设备不支持该算法'; return; }
      const freqs = this.parseFreqs(this.ssvepFreqsInput);
      if (freqs.length === 0) {
        this.ssvepResultText = '请输入有效频率列表，例如 8.6, 9.6';
        return;
      }
      const windowTime = Number(this.ssvepWindowTime);
      if (this.ssvepEngine === 'project1_online_tdca' &&
          (freqs.length !== 2 || Math.abs(freqs[0]-freqs[1]) < 0.1 || freqs.some(f => f < 8 || f > 40) || !Number.isFinite(windowTime) || windowTime < 0.5 || windowTime > 5)) {
        this.ssvepResultText = '请输入两个不同的 8–40 Hz 频率，窗口 0.5–5 s';
        return;
      }
      try{await this.beginCollection('ssvep',{frequencies:freqs,calibrationTarget:this.ssvepCalibrationLabel,typingCandidate:this.typingSelected});}catch(e){this.ssvepResultText=e.message;return;}
      const standaloneWindow=!this.ssvepStimulusOpen;
      const stimulusGeneration = this.ssvepContinuousGeneration;
      this.ssvepBusy = true; if (!keepResult) this.ssvepPrediction = null;
      try {
        if(this.ssvepStimulusOpen){this.ssvepPendingOnset=true;this.ssvepTrialActive=true;await new Promise(resolve=>requestAnimationFrame(resolve));
          if(!this.ssvepStimulusOpen || stimulusGeneration!==this.ssvepContinuousGeneration)return;}
        const result = await this.requestProtocol(
        'core',
        '/web/ssvep/classify',
        {
          markerId: 'marker-' + Date.now(),
          markerType: 'CLASSIFY_REQUEST',
          markerAt: Date.now(),
          freqs,
          window_time: Number(this.ssvepWindowTime),
          engine: this.ssvepEngine, allowSimulation:false, decoder:this.ssvepDecoder,
          evaluationTarget:this.ssvepCalibrationLabel?'':this.ssvepEvaluationTarget,
          channels: this.ssvepChannels.split(',').map(x => x.trim()).filter(Boolean),
          minMargin: Number(this.ssvepMinMargin),
          minScore: Number(this.ssvepMinScore),
          calibrationLabel: this.ssvepCalibrationPresentation==='single' ? '' : this.ssvepCalibrationLabel,
          diagnosticTarget: this.ssvepCalibrationPresentation==='single' ? this.ssvepCalibrationLabel : '',
          presentationMode: this.ssvepCalibrationLabel && this.ssvepCalibrationPresentation==='single' ? 'single_check' : 'dual',
          refreshRate: Number(this.ssvepRefreshRate),
          stimulusLayout:this.ssvepLayout(),
          stimulusTiming:{...this.ssvepTimingStats,stimulusOnsetAtMs:this.ssvepStimulusOnsetAtMs},
          ...(String(this.ssvepActualTarget).trim() ? { actualTarget: String(this.ssvepActualTarget).trim() } : {}),
        },
        (text) => {
          this.ssvepResultText = text;
        },
      );
        if (stimulusGeneration === this.ssvepContinuousGeneration && this.ssvepPrediction) {
          this.ssvepPredictionAt=new Date().toLocaleTimeString();
          if(this.ssvepPrediction.calibrationCounts)this.ssvepCalibrationCounts=this.ssvepPrediction.calibrationCounts;
          if(this.ssvepPrediction.evaluationTarget){const s=this.ssvepEvaluationStats;s.total++;if(this.ssvepPrediction.evaluationCorrect)s.correct++;if(this.ssvepPrediction.accepted)s.decided++;}
        }
        return result;
      } finally { if(this.ssvepTrialActive){await this.collectionEvent('SSVEP_STIM_OFFSET',{frequencies:freqs,target:this.ssvepCalibrationLabel,prediction:this.ssvepPrediction,timingError:this.ssvepTimingError}).catch(()=>{});}this.ssvepTrialActive=false; if (stimulusGeneration !== this.ssvepContinuousGeneration) this.ssvepPrediction = null; this.ssvepBusy = false;if(standaloneWindow)await this.finishCollection('ssvep','completed',{prediction:this.ssvepPrediction}).catch(e=>{this.ssvepResultText=e.message;}); }
    },
    async startDiagnosticPreview() {
      if (!this.canStartDiagnosticPreview) return false;
      return this.startStream(true);
    },
    async startStream(diagnostic = false) {
      diagnostic = diagnostic === true;
      if (!this.hasBridge || this.streamBusy || this.workflowBusy || this.impedanceBusy || this.contactPolicyBusy || this.huirenBusy || this.pyStreaming) return false;
      this.contactNow = Date.now();
      if (!this.pyConnected) { this.workflowError = '设备未连接'; this.eegStage = 'device'; return false; }
      if (diagnostic && !this.canStartDiagnosticPreview) return false;

      if (this.eegDataMode === 'offline') this.closeOfflineEeg();
      this.stopImpedanceMonitor(); this.impedanceOpen = false;
      this.eegReviewPage=null;this.eegFrozenSweep=null;this.eegDisplayFrozen=false;this.initialRangePending=!this.isHuiren;
      this.liveWaveformBuffer = markRaw(createWaveformBuffer(4000));
      this.waveformBuffer=this.liveWaveformBuffer; this.rawMonitorSeen=false;
      this.acquisitionGapCount=0;this.eegLastSeq=null; this.eegLastFrameAt=0; this.eegFrameIntervals=[]; this.liveElapsedSeconds=0;
      this.lastRawDisplayEnd=null;
      this.waveformMeta = this.isReplayDevice ? '等待回放数据' : '等待设备真实数据';
      this.renderWave?.();
      this.streamBusy = true; this.workflowError = '';
      try {
        await this.updateDisplayFiltering();
        const response = await this.requestProtocol('py', '/bci/stream/start', { requireHardware: !this.isReplayDevice, ...(diagnostic ? {diagnosticPreview:true} : {}) }, text => { this.streamResultText = text; });
        if (!response || response.kind === 'error' || !this.pyStreaming) {
          this.workflowError = this.streamResultText;
          this.eegStage = this.pyConnected ? 'acquisition' : 'device'; this.impedanceOpen = false;
          return false;
        }
        this.eegStage = 'acquisition'; return true;
      } finally { this.streamBusy = false; }
    },
    async stopStream() {
      if (!this.hasBridge || this.streamBusy) return false;
      this.streamBusy = true; this.stopImpedanceMonitor();
      try {
        if (this.isRecording) await this.stopRecording();
        if (this.isRecording) return false;
        const response = await this.requestProtocol('py', '/bci/stream/stop', {}, text => { this.streamResultText = text; });
        return !!response && response.kind !== 'error' && !this.pyStreaming;
      } finally { this.streamBusy = false; }
    },
    async connectPyDevice() {
      if (!this.hasBridge || this.connectBusy || this.connectionRecovering || this.workflowBusy || this.replayUploading || this.deviceConfigBusy || this.isRecording || this.pyStreaming) return;
      this.connectBusy = true; this.workflowError = '';
      try {
        if (this.eegDataMode === 'offline') this.closeOfflineEeg();
        if (this.connectionRetryRequired || this.pyDeviceStatus === 'connecting' || this.pyDeviceStatus === 'error' || this.pySdkPendingOperation || this.pyContactReadFaulted) {
          await this.recoverDeviceConnection();
        }
        const epoch = this.connectionEpoch || 0;
        if (['disconnected', 'error'].includes(this.pyDeviceStatus) && !await this.applyDeviceConfiguration()) { this.connectionRetryRequired = true; return; }
        if (epoch !== (this.connectionEpoch || 0)) return;
        this.resetImpedanceState();
        const response = await this.requestProtocol('py', '/bci/device/connect', {}, text => { this.streamResultText = text; });
        if (epoch !== (this.connectionEpoch || 0)) return;
        if (!response || response.kind === 'error') { this.connectionRetryRequired = true; this.workflowError = this.streamResultText; return; }
        const deadline = Date.now() + 12000;
        while (Date.now() < deadline && this.pyDeviceStatus === 'connecting') {
          await new Promise(resolve => setTimeout(resolve, 250));
          if (epoch !== (this.connectionEpoch || 0)) return;
          if (!await this.refreshPyStatus(false)) break;
        }
        if (epoch !== (this.connectionEpoch || 0)) return;
        if (this.pyConnected) {
          this.connectionRetryRequired = false;
          this.eegStage = 'acquisition'; this.impedanceOpen = false;
          this.stopImpedanceMonitor();
          this.eegChannelGroup='clinical';
          if(this.isHuiren){this.eegDisplayFilter='0.5-40';this.eegNotch=50;this.eegCenterSignal=true;this.eegSensitivity=25;}
          await this.startStream(false);
        } else {
          const failure = this.pyError || this.streamResultText || '连接未成功，请确认设备就绪后重试';
          this.connectionRetryRequired = true;
          // Huiren connect failure already releases COM; retain its diagnostics for review.
          if (!this.isHuiren) await this.recoverDeviceConnection();
          this.workflowError = failure;
        }
      } catch (error) {
        this.connectionRetryRequired = true;
        this.workflowError = this.formatError(error);
      } finally { this.connectBusy = false; }
    },
    async disconnectPyDevice() {
      this.stopImpedanceMonitor();
      if (this.isRecording) await this.stopRecording();
      if (this.pyDeviceStatus === 'streaming') await this.stopStream();
      await this.requestProtocol('py', '/bci/device/disconnect', {}, (text) => {
        this.streamResultText = text;
      });
      this.resetImpedanceState();
    },
    async refreshPyStatus(updateText = true) {
      if (!this.deviceProfilesReady && !this.deviceProfilesLoading) this.loadDeviceProfiles();
      return await this.requestProtocol('py', '/bci/device/status', {}, (text) => {
        if (updateText) this.streamResultText = text;
      });
    },
    async reconnectPyDevice() {
      if (this.isRecording || this.pyStreaming || this.connectBusy) return;
      this.connectionRetryRequired = true;
      await this.connectPyDevice();
    },
    resetImpedanceState() {
      this.stopImpedanceMonitor();
      this.huirenMessage='';this.huirenSubjectReady=false;this.huirenStatus=null;
      this.contactPolicyApplied = false;
      this.contactStableReadings = 0;
      this.contactQuietConfirmed = false;
      this.externalContactVerified = false;
      this.externalContactChecked = false;
      this.ponyModeExited = false;
      this.diagnosticPreview = false;
      this.contactOverrideEnabled = false;
      this.contactOverrideConfirmedAt = 0;
      this.contactOverrideAcknowledged = false;
      this.impedanceDiagnostics = null;
      this.impedanceChannels = [];
      this.impedanceSummary = { total: 0, good: 0, acceptable: 0, poor: 0, unknown: 0, passed: false };
      this.impedanceUpdatedAt = 0;
      this.impedanceMessage = '待检测';
    },
    async continueWithContactOverride() {
      if (!this.canBypassContact) return false;
      if (this.isReplayDevice || this.selectedEegProfileId === 'offline_replay') { this.impedanceMessage='当前为离线回放，请切换实时采集并连接设备'; return false; }
      this.contactOverrideBusy = true;
      this.stopImpedanceMonitor();
      try {
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/device/contact-override', {
            enabled: true, requireHardware:true,
            vendorModeExited: !this.isExternalNeuracle || this.ponyModeExited,
          }),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '风险确认失败');
        applyPyProtocolMessage(this, response);
        this.impedanceMessage = '已记录风险确认；检测结果仍保留为未通过/未确认。';
      } catch (error) {
        this.impedanceMessage = this.formatError(error);
        return false;
      } finally { this.contactOverrideBusy = false; }
      return this.startStream(false);
    },
    async refreshImpedance() {
      if (!this.contactPolicyApplied || !this.contactQuietConfirmed) return;
      if (!this.hasBridge || !this.pyCapabilities.impedance || this.impedanceBusy || !this.pyConnected || !this.impedanceOpen || this.contactCollectionActive || this.contactPolicyBusy) return;
      this.impedanceBusy = true;
      try {
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/device/impedance', {}),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '阻抗读取失败');
        applyPyProtocolMessage(this, response);
        const imp = response.payload?.impedance || {};
        this.impedanceChannels = Array.isArray(imp.channels) ? imp.channels : [];
        this.impedanceSummary = imp.summary || this.impedanceSummary;
        this.impedanceUpdatedAt = Number(imp.updatedAt) || Date.now();
        this.contactStableReadings = Number(imp.stableReadings) || 0;
        this.contactNow = Date.now();
        this.impedanceDiagnostics = imp.diagnostics || null;
        this.impedanceMessage = contactReadMessage(this.impedanceSummary, this.impedanceDiagnostics, this.contactStableReadings);
        if (contactAllUnknown(this.impedanceSummary)) this.stopImpedanceMonitor();
      } catch (error) {
        this.stopImpedanceMonitor();
        this.contactPolicyApplied = false;
        this.impedanceSummary = { ...this.impedanceSummary, passed: false };
        this.contactStableReadings = 0;
        this.impedanceUpdatedAt = 0;
        this.impedanceDiagnostics = null;
        this.impedanceMessage = '检测读取失败：' + this.formatError(error);
      } finally {
        this.impedanceBusy = false;
      }
    },
    startImpedanceMonitor() {
      this.stopImpedanceMonitor();
      if (contactAllUnknown(this.impedanceSummary)) return;
      if (!this.contactPolicyApplied || !this.contactQuietConfirmed) return;
      if (!this.pyCapabilities.impedance || !this.pyConnected || !this.impedanceOpen || this.contactCollectionActive) return;
      const tick = async () => {
        this.contactNow = Date.now();
        if (!this.contactPolicyApplied || !this.contactQuietConfirmed || !this.pyConnected || !this.impedanceOpen || this.contactCollectionActive) { this.stopImpedanceMonitor(); return; }
        await this.refreshImpedance();
      };
      this.impedanceAutoTimer = setInterval(tick, 3000);
    },
    stopImpedanceMonitor() {
      if (this.impedanceAutoTimer) clearInterval(this.impedanceAutoTimer);
      this.impedanceAutoTimer = null;
    },
    async toggleImpedancePanel() {
      if(this.impedanceOpen)return this.closeContactPanel();
      if(!this.canOpenContact)return false;
      this.contactTransitionBusy=true;this.workflowError='';
      const resume=this.pyStreaming;
      try{
        if(this.pyStreaming && !await this.stopStream())throw Error(this.streamResultText||'监看未停止');
        if(!this.pyConnected)throw Error('设备已断开');
        this.contactResumeMonitor=resume;this.eegStage='acquisition';this.impedanceOpen=true;
        return true;
      }catch(error){this.workflowError=this.formatError(error);return false;}
      finally{this.contactTransitionBusy=false;}
    },
    async closeContactPanel() {
      if(this.impedanceBusy||this.contactPolicyBusy||this.contactTransitionBusy)return false;
      this.stopImpedanceMonitor();
      if(this.huirenBusy){await this.huirenStop();return false;}
      this.impedanceOpen=false;
      const resume=this.contactResumeMonitor;this.contactResumeMonitor=false;
      if(resume&&this.pyConnected)return this.startStream(false);
      return true;
    },
    stopContactDetection() {this.stopImpedanceMonitor();this.impedanceMessage='检测已停止';},
    toggleDisplayFreeze() {
      if(this.eegDisplayFrozen){this.returnLiveDisplay();return;}
      this.eegFrozenSweep=markRaw(snapshotSweep(sweepWindow(this.liveWaveformBuffer,this.eegReviewPage)));
      this.eegDisplayFrozen=true;this.renderWave();
    },
    reviewSweep(direction) {
      const b=sweepBounds(this.liveWaveformBuffer), current=this.liveSweepFrame.page;
      this.eegReviewPage=Math.max(b.earliest,Math.min(b.latest,current+direction));
      this.eegFrozenSweep=markRaw(snapshotSweep(sweepWindow(this.liveWaveformBuffer,this.eegReviewPage)));
      this.eegDisplayFrozen=true;this.renderWave();
    },
    returnLiveDisplay(){this.eegDisplayFrozen=false;this.eegFrozenSweep=null;this.eegReviewPage=null;this.renderWave();},
    invalidateContactPolicy() {
      this.contactPolicyApplied = false;
      this.impedanceSummary = { ...this.impedanceSummary, passed: false };
      this.contactStableReadings = 0;
      this.stopImpedanceMonitor();
      this.impedanceMessage = '待确认';
    },
    async applyContactPolicy() {
      if (!this.hasBridge || !this.impedanceOpen || this.contactCollectionActive || this.contactPolicyBusy || this.impedanceBusy) return;
      this.contactPolicyBusy = true;
      this.stopImpedanceMonitor();
      try {
        const boruien = ['boruien_eeg32pro','offline_replay'].includes(this.selectedEegProfileId);
        const payload = boruien ? {
          requiredChannels: this.contactScope === 'all' ? null : this.contactTargets.replaceAll('，', ',').split(',').map(x => x.trim()).filter(Boolean),
          earReference: this.contactEarReference,
          quietConfirmed: this.contactQuietConfirmed,
        } : { externalVerified: this.externalContactChecked, vendorModeExited: this.ponyModeExited };
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/device/contact-policy', payload),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '应用检测设置失败');
        applyPyProtocolMessage(this, response);
        this.contactPolicyApplied = true;
        this.impedanceMessage = boruien ? '检测中' : '已确认';
      } catch (error) {
        this.contactPolicyApplied = false;
        this.impedanceMessage = this.formatError(error);
      } finally { this.contactPolicyBusy = false; }
      if (this.pyCapabilities.impedance && this.contactPolicyApplied) { await this.refreshImpedance(); this.startImpedanceMonitor(); }
    },
    async exportContactSnapshot() {
      if (!this.impedanceUpdatedAt) return;
      try {
        const rows = [this.isHuiren ? '硬件CH,物理位置,检测通道,等级,阻抗kOhm,检测时间,数据来源' : '通道,物理位置,关注通道,等级,峰峰值微伏,检测时间,数据来源'];
        for (const item of this.impedanceChannels) rows.push([this.isHuiren ? 'CH'+String(item.hardwareChannel || '').padStart(2,'0') : item.channel, item.physicalLocation || item.channel, item.required ? '是' : '否', this.impedanceLevelLabel(item.level), item.value ?? '', new Date(item.measuredAt || this.impedanceUpdatedAt).toISOString(), this.isHuiren ? 'HUIREN_LEADOFF_KOHM' : this.isReplayDevice ? 'REPLAY_TEST_SIMULATED_CONTACT' : 'BORUIEN_SDK'].join(','));
        const result = await this.tauriGlobal.core.invoke('export_eeg_files', { files: [{ name: (this.isHuiren ? 'Huiren-impedance-kohm-' : this.isReplayDevice ? 'REPLAY-TEST-contact-quality-' : 'Boruien-contact-quality-') + this.impedanceUpdatedAt + '.csv', contents: '\uFEFF' + rows.join('\r\n') }] });
        this.impedanceMessage = '检测快照已导出：' + result.path;
        if(this.isHuiren)this.huirenMessage=this.impedanceMessage;
      } catch (error) { this.impedanceMessage = '导出失败：' + this.formatError(error); if(this.isHuiren)this.huirenMessage=this.impedanceMessage; }
    },
    async exportRawContactResult() {
      if (!this.impedanceDiagnostics) return;
      try {
        const snapshot = { capturedAt: new Date(this.impedanceUpdatedAt).toISOString(), deviceProfileId:this.pyDeviceProfileId,
          deviceName:this.uiDeviceName, diagnostics:this.impedanceDiagnostics, summary:this.impedanceSummary,
          channels:this.impedanceChannels, contactPolicyApplied:this.contactPolicyApplied, diagnosticPreview:this.diagnosticPreview };
        const result = await this.tauriGlobal.core.invoke('export_eeg_files', {files:[{
          name:'Boruien-contact-raw-' + this.impedanceUpdatedAt + '.json', contents:JSON.stringify(snapshot, null, 2) }]});
        this.impedanceMessage = '原始检测结果已导出：' + result.path;
      } catch (error) { this.impedanceMessage = '导出失败：' + this.formatError(error); if(this.isHuiren)this.huirenMessage=this.impedanceMessage; }
    },
    impedanceLevelLabel(level) {
      return ({ good: '好', acceptable: '较好', poor: '差', unknown: '未知' })[level] || '未知';
    },
    async startRecording() {
      if (!this.canStartRecording) return;
      let naming;try{naming=await this.requestRecordingName('manual');if(!naming)return;}catch(e){this.streamResultText=this.formatError(e);return;}
      if(!this.canStartRecording)return;
      const version = beginRecordingCommand(this, 'start');
      this.recordingMarkerCount = 0; this.exportStatus = '';
      try {
        const result = await withDeadline(() => this.tauriGlobal.core.invoke('start_recording',naming));
        if (confirmRecordingCommand(this, version, result)) this.streamResultText = '录制中';
        this.addLog('start_recording', JSON.stringify(result));
      } catch (error) {
        if (version === this.recordingCommandVersion && version > this.recordingConfirmedVersion) {
          this.recordingUnknown = true;
          this.streamResultText = this.formatError(error);
          this.addLog('start_recording', this.streamResultText);
        }
      } finally {
        if (version === this.recordingCommandVersion) { this.recordingBusy = false; this.recordingOperation = ''; }
      }
      if (version === this.recordingCommandVersion && this.recordingUnknown) await this.getRecordingStatus();
    },
    async stopRecording() {
      if (!this.canStopRecording) return;
      const version = beginRecordingCommand(this, 'stop');
      try {
        const result = await withDeadline(() => this.tauriGlobal.core.invoke('stop_recording'));
        if (confirmRecordingCommand(this, version, result)) { this.streamResultText = '录制已保存'; this.exportStatus = '已保存'; }
        this.addLog('stop_recording', JSON.stringify(result));
      } catch (error) {
        if (version === this.recordingCommandVersion && version > this.recordingConfirmedVersion) {
          this.recordingUnknown = true;
          this.streamResultText = this.formatError(error);
          this.addLog('stop_recording', this.streamResultText);
        }
      } finally {
        if (version === this.recordingCommandVersion) { this.recordingBusy = false; this.recordingOperation = ''; }
      }
      if (version === this.recordingCommandVersion && this.recordingUnknown) await this.getRecordingStatus();
      if (!this.isRecording && !this.recordingUnknown) await this.loadRecordingSegments();
    },
    async uploadLogs() {
      if (!this.hasBridge || this.uploadingLogs) {
        return;
      }

      this.uploadingLogs = true;
      this.logUploadResultText = '日志上报中...';
      try {
        const token = await this.ensureToken();
        if (!token) {
          this.logUploadResultText = '日志上报失败: Token 不可用';
          return;
        }

        const result = await this.tauriGlobal.core.invoke('upload_log_files', {
          backendAuthToken: token,
          backendBaseUrl: this.backendBaseUrl || undefined,
        });
        this.logUploadResultText = [
          '日志上报成功',
          `core: ${result.coreLog?.url || '--'}`,
          `py: ${result.pythonLog?.url || '--'}`,
        ].join('\n');
        this.addLog('upload_log_files', JSON.stringify(result, null, 2));
      } catch (error) {
        this.logUploadResultText = '日志上报失败: ' + this.formatError(error);
        this.addLog('upload_log_files', this.formatError(error));
      } finally {
        this.uploadingLogs = false;
      }
    },
    async getRecordingStatus() {
      if (!this.hasBridge || this.recordingStatusBusy) return;
      this.recordingStatusBusy = true;
      const version = this.recordingCommandVersion, requestedAt = Date.now();
      try {
        const result = await withDeadline(() => this.tauriGlobal.core.invoke('get_recording_status'), 5000);
        if (!this.recordingBusy && version === this.recordingCommandVersion && this.recordingConfirmedAt <= requestedAt) {
          applyRecordingState(this, result);
          this.streamResultText = this.isRecording ? '录制中' : '录制已停止';
          if (!this.isRecording) this.loadRecordingSegments();
        }
      } catch (error) { this.addLog('get_recording_status', this.formatError(error)); }
      finally { this.recordingStatusBusy = false; }
    },
    async requestProtocol(target, path, payload, onText) {
      const epoch = this.connectionEpoch || 0;
      onText('请求中...');
      try {
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope(target, path, payload),
        });
        if (epoch !== (this.connectionEpoch || 0)) return null;
        applyPyProtocolMessage(this, response);
        onText(this.summarizeProtocolResponse(response));
        this.addLog(path, JSON.stringify(response, null, 2));
        if (path === '/web/mi/training/start' && response.kind !== 'error') this.legacyMiActive = true;
        if (path === '/web/mi/training/stop' && response.kind !== 'error') this.legacyMiActive = false;
        if (path === '/web/ssvep/classify') { this.ssvepPrediction = response.kind === 'error' ? null : response.payload; if (this.paradigmPage === 'typing' && this.typingPendingAt && this.ssvepPrediction && Date.now()-this.typingPendingAt < 60000) { this.typingSnapshot = {...this.ssvepPrediction}; this.typingSnapshotAt = Date.now(); } }
        return response;
      } catch (error) {
        const text = this.formatError(error);
        onText(text);
        this.addLog(path, text);
        return null;
      }
    },
    handleProtocolMessage(message) {
      if (this.connectionRecovering || !this.isEnvelope(message)) {
        return;
      }

      if (message.path === '/bci/eeg/gap') {
        this.acquisitionGapCount++;if(message.payload?.recordingInterrupted){this.workflowError=message.payload.miTaskContinues?'数据缺口：已分段录制，任务已暂停':'数据缺口：录制已保存，监看继续';this.legacyMiActive=false;}
        if(message.payload?.miStatus && typeof this.miApply==='function')this.miApply(message.payload.miStatus);
        this.getRecordingStatus();return;
      }
      if (message.path === '/bci/eeg/raw') {
        try { this.acceptLiveFrame(decodeDisplayFrame(message.payload),true); }
        catch(e) { this.workflowError=this.formatError(e); }
        return;
      }
      // The compact preview is for legacy/XR consumers only, never a raw-display fallback.
      if (message.path === '/bci/eeg/preview') return;

      if (shouldLogDebug(`handleProtocolMessage:${message.path}`)) {
        console.log('[DEBUG] handleProtocolMessage:', message.path, message.kind);
      }
      if (shouldAddUiLog(message.path)) {
        this.addLog(message.path, JSON.stringify(message.payload));
      }

      applyPyProtocolMessage(this, message);

      if (message.path === '/bci/recording/stopped') this.loadRecordingSegments();

      if (message.path === '/bci/classification/result') {
        this.xrResultText =
          '最近识别结果: ' +
          this.formatLabel(message.payload.label) +
          ' (' +
          this.formatValue(message.payload.score) +
          ')';
      }

      if (message.path === '/xr/result/set') {
        this.xrResultText =
          '最近 XR 下发结果: ' +
          this.formatLabel(message.payload.label) +
          ' (' +
          this.formatValue(message.payload.score) +
          ')';
      }
    },
    clearAllLogs() {
      clearLogs(this);
    },
    addLog(title, text) {
      const summarizedText = this.summarizeLogText(title, text);
      this.logs.unshift({
        id: 'log-' + Date.now() + '-' + Math.random().toString(16).slice(2, 7),
        title,
        text: summarizedText,
        ts: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      });
      if (this.logs.length > 120) {
        this.logs.splice(120);
      }
    },
    createEnvelope(target, path, payload) {
      return {
        id: 'bci-web-' + Date.now() + '-' + Math.random().toString(16).slice(2, 8),
        replyTo: null,
        source: 'web',
        target,
        kind: 'request',
        path,
        ts: Date.now(),
        payload: payload || {},
      };
    },
    isEnvelope(value) {
      return (
        value &&
        typeof value === 'object' &&
        typeof value.id === 'string' &&
        typeof value.path === 'string' &&
        typeof value.kind === 'string'
      );
    },
    renderWave() {
      this.miRenderMonitor();
      if (this.activeTab !== 'files' && (this.activeTab !== 'eeg' || this.eegStage !== 'acquisition')) return;
      const canvas = document.getElementById('waveform-canvas');
      if (canvas) {
        canvas.style.height=Math.max(420,this.eegChannelIndices.length*this.eegLaneHeight+58)+'px';
        const backendMatches = this.eegDataMode === 'live' && this.liveDisplayFilterApplied === this.eegDisplayFilter && Number(this.liveDisplayNotchApplied) === Number(this.eegNotch);
        const live=this.eegDataMode!=='offline';
        const sweep=live?this.liveSweepFrame:null;
        const input=live?{...sweep,values:sweep.channels[0]||[]}:this.waveformBuffer;
        const filtered=displayBuffer(input,backendMatches?'raw':this.eegDisplayFilter,backendMatches?0:this.eegNotch);
        const drawSweep=sweep?{...sweep,previous:displayBuffer({...input,channels:sweep.previous},backendMatches?'raw':this.eegDisplayFilter,backendMatches?0:this.eegNotch).channels}:null;
        this.eegClippedChannels=this.eegChannelIndices.filter(i=>{const row=filtered.channels[i]||[];const baseline=this.eegCenterSignal?finiteMedian(row):0;return row.some(v=>Number.isFinite(v)&&Math.abs(v-baseline)>this.eegSensitivity);}).length;
        renderWaveform(canvas, filtered, {
          channelIndices:this.eegChannelIndices, sensitivity:this.eegSensitivity,centerSignal:this.eegCenterSignal,
          windowSeconds:live?LIVE_WINDOW_SECONDS:this.eegWindowSeconds, sweep:drawSweep, comparePrevious:this.eegComparePrevious,
          focusedChannel:this.eegFocusedChannel,markers:this.visibleMarkers,
          windowStartSeconds:live?sweep.startSeconds:this.offlineCursorSeconds-this.eegWindowSeconds,
          windowEndSeconds:live?sweep.endSeconds:this.offlineCursorSeconds,
        });
      }
    },
    async updateDisplayFiltering() {
      if (this.eegDataMode === 'offline' || !this.hasBridge) { this.updateWaveformView(); return; }
      const previousBand = this.liveDisplayFilterApplied;
      const previousNotch = this.liveDisplayNotchApplied;
      try {
        const response = await this.tauriGlobal.core.invoke('protocol_request', {
          message: this.createEnvelope('py', '/bci/stream/display-filter', { band: this.eegDisplayFilter, notch: Number(this.eegNotch) }),
        });
        if (response.kind === 'error') throw new Error(response.payload?.message || '显示滤波设置失败');
        const status = response.payload?.displayFilter || {};
        this.liveDisplayFilterApplied = status.band;
        this.liveDisplayNotchApplied = Number(status.notch) || 0;
        this.liveWaveformBuffer = markRaw(createWaveformBuffer(4000));
        this.waveformBuffer = this.liveWaveformBuffer;
        this.displayFilterMessage='';this.eegFrozenSweep=null;this.eegDisplayFrozen=false;this.eegReviewPage=null;
      } catch (error) {
        this.liveDisplayFilterApplied = previousBand;
        this.liveDisplayNotchApplied = previousNotch;
        this.eegDisplayFilter = previousBand || 'raw';
        this.eegNotch = Number(previousNotch) || 0;
        this.displayFilterMessage = this.formatError(error);
      }
      this.updateWaveformView();
    },
    selectWaveformChannel(event) {
      if (this.eegDragging) return;
      const channel = hitTestWaveformChannel(event.currentTarget, this.eegChannelIndices, event.clientY);
      this.eegFocusedChannel = this.eegFocusedChannel === channel ? null : channel;
      this.renderWave();
    },
    clearChannelFocus() {
      this.eegFocusedChannel = null;
      this.renderWave();
    },
    beginWaveformDrag(event) {
      if (this.eegDataMode !== 'offline') return;
      this.eegDragging = false;
      this.eegDragStartX = event.clientX;
      this.eegDragStartCursor = this.offlineCursorSeconds;
      event.currentTarget.setPointerCapture?.(event.pointerId);
    },
    dragWaveform(event) {
      if (this.eegDataMode !== 'offline' || !event.currentTarget.hasPointerCapture?.(event.pointerId)) return;
      const delta = event.clientX - this.eegDragStartX;
      if (Math.abs(delta) > 3) this.eegDragging = true;
      const seconds = -(delta / Math.max(1, event.currentTarget.clientWidth)) * this.eegWindowSeconds;
      this.offlineCursorSeconds = Math.max(0, Math.min(this.offlineDuration, this.eegDragStartCursor + seconds));
      this.loadOfflineWindow();
    },
    endWaveformDrag(event) {
      event.currentTarget.releasePointerCapture?.(event.pointerId);
      setTimeout(() => { this.eegDragging = false; }, 0);
    },
    scrollWaveform(event) {
      if (this.eegDataMode !== 'offline') return;
      event.preventDefault();
      this.stopOfflinePlayback();
      const step = event.shiftKey ? 0.1 : 0.5;
      this.offlineCursorSeconds = Math.max(0, Math.min(this.offlineDuration, this.offlineCursorSeconds + Math.sign(event.deltaY) * step));
      this.loadOfflineWindow();
    },
    rejectLiveSource() {
      this.liveWaveformBuffer=markRaw(createWaveformBuffer(4000));
      if (this.eegDataMode !== 'offline') this.waveformBuffer=this.liveWaveformBuffer;
      this.waveformMeta='数据来源不匹配，等待设备真实数据';
      this.workflowError=LIVE_SOURCE_MISMATCH_MESSAGE;
      this.renderWave?.();
    },
    async exportSignalDiagnostic() {
      if(!this.hasBridge || this.signalDiagnosticBusy)return;
      this.signalDiagnosticBusy=true;this.signalDiagnosticMessage='';
      try {
        const response=await this.tauriGlobal.core.invoke('protocol_request',{message:this.createEnvelope('py','/bci/device/signal-diagnostic',{})});
        if(response.kind==='error')throw new Error(response.payload?.message || '导出失败');
        const result=await this.tauriGlobal.core.invoke('export_eeg_files',{files:[{name:'MindSoul-signal-diagnostic-'+Date.now()+'.json',contents:JSON.stringify(response.payload,null,2)}]});
        this.signalDiagnosticMessage='已导出：'+result.path;
      }catch(e){this.signalDiagnosticMessage=this.formatError(e);}finally{this.signalDiagnosticBusy=false;}
    },
    autoWaveformRange() {
      const frame=this.eegDataMode==='live'?this.liveSweepFrame:this.waveformBuffer;
      const shown=displayBuffer(frame,this.eegDataMode==='live'&&this.liveDisplayFilterApplied===this.eegDisplayFilter?'raw':this.eegDisplayFilter,0);
      this.eegSensitivity=suggestDisplayRange(shown.channels,this.eegChannelIndices,this.eegCenterSignal);this.updateWaveformView();
    },
    acceptLiveFrame(payload, raw) {
      if (!payload?.data?.length) return;
      if (!acceptsHardwareFrame(this.selectedEegProfileId,payload)) { this.rejectLiveSource(); return; }
      if (this.workflowError === LIVE_SOURCE_MISMATCH_MESSAGE) this.workflowError = '';
      this.pyDataSource=payload.dataSource || this.pyDataSource;
      const seq = Number(payload.seq);
      if (Number.isFinite(seq) && this.eegLastSeq === seq) return;
      if(raw && Number.isFinite(Number(payload.sourceEndSample))) {
        const end=Number(payload.sourceEndSample), start=end-Number(payload.sampleCount);
        this.lastRawDisplayEnd=end;
      }
      if (raw && !this.rawMonitorSeen) {
        this.rawMonitorSeen = true;
        this.liveWaveformBuffer = markRaw(createWaveformBuffer(4000));
        this.liveElapsedSeconds = 0;
      }
      const rate = Number(payload.samplingRate) || 100;
      this.liveWaveformBuffer.capacity = Math.ceil(rate * LIVE_HISTORY_SECONDS);
      appendTimedDisplayFrame(this.liveWaveformBuffer, payload);
      this.liveWaveformBuffer.endSample=Number(payload.sourceEndSample)>0?Number(payload.sourceEndSample):this.liveWaveformBuffer.totalSamples;
      this.liveDisplayFilterApplied = payload.displayFilterApplied ?? this.liveDisplayFilterApplied;
      this.liveDisplayNotchApplied = payload.displayNotchApplied ?? this.liveDisplayNotchApplied;
      this.waveformRevision++;
      this.liveElapsedSeconds = Number(payload.sourceEndSample) > 0
        ? Number(payload.sourceEndSample) / (Number(payload.sourceSamplingRate) || rate)
        : this.liveWaveformBuffer.totalSamples / rate;
      const now = performance.now();
      if (this.eegLastFrameAt) {
        this.eegFrameIntervals.push(now - this.eegLastFrameAt);
        if (this.eegFrameIntervals.length > 30) this.eegFrameIntervals.shift();
        const avg = this.eegFrameIntervals.reduce((a,b)=>a+b,0)/this.eegFrameIntervals.length;
        this.eegFrameRate = avg > 0 ? 1000/avg : 0;
      }
      if (this.eegLastSeq !== null && Number.isFinite(seq) && seq > this.eegLastSeq+1) this.eegPacketLoss += seq-this.eegLastSeq-1;
      if (Number.isFinite(seq)) this.eegLastSeq=seq;
      this.eegLastFrameAt=now;
      if (this.eegDataMode === 'offline') return;
      this.waveformBuffer=this.liveWaveformBuffer;
      this.pySamplingRate=Number(payload.sourceSamplingRate) || rate; this.pyChannelCount=payload.data.length;
      this.pySampleCount=payload.data[0].length; this.pyLastSeq=payload.seq;
      this.waveformMeta=this.isReplayDevice?'回放':'实时';
      if(this.initialRangePending && this.liveWaveformBuffer.totalSamples>=rate){this.initialRangePending=false;this.autoWaveformRange();}

      if (typeof this.attentionOnFrame === 'function') this.attentionOnFrame();
      if (!this.waveRenderPending) {
        this.waveRenderPending = true;
        requestAnimationFrame(() => {
          this.waveRenderPending = false;
          const nowPaint = performance.now();
          if (nowPaint - this.lastWaveRenderAt >= 60) {
            this.lastWaveRenderAt = nowPaint;
            this.renderWave();
          }
        });
      }
    },
    closeOfflineEeg() {
      this.stopOfflinePlayback();
      this.eegDataMode='live'; this.offlineFileName=''; this.offlineSourceFile=null; this.offlineChannels=[];
      this.offlineLabels=[]; this.offlineDuration=0; this.offlineCursorSeconds=0;
      this.offlineSamplingRate=0; this.offlineError=''; this.eegFocusedChannel=null;
      this.waveformBuffer=this.liveWaveformBuffer;
      this.pySamplingRate=this.liveWaveformBuffer.samplingRate;
      this.pyChannelCount=this.liveWaveformBuffer.channels.length;
      this.waveformMeta=this.liveWaveformBuffer.channels.length ? '实时缓冲区' : '等待真实设备采集';
      this.renderWave();
    },
    async addEegMarker() {
      if (this.markerBusy) return;
      const offline=this.eegDataMode==='offline';
      if (!offline && this.pyDeviceStatus !== 'streaming') { this.exportStatus='请先开始采集再添加实时标记'; return; }
      const wallTime=Date.now();
      const marker={id:globalThis.crypto?.randomUUID?.() || String(wallTime),
        time:offline ? this.offlineCursorSeconds : this.liveElapsedSeconds,
        label:String(this.eegMarkerLabel || '事件').trim().slice(0,40) || '事件',
        file:offline ? this.offlineFileName : this.liveSessionId,
        wallTime, seq:this.eegLastSeq, persisted:false, color:'#d14f42'};
      if (!offline && this.isRecording && this.hasBridge) {
        this.markerBusy=true;
        try {
          const response=await this.tauriGlobal.core.invoke('protocol_request', {message:this.createEnvelope('py','/xr/marker/report', {
            markerId:marker.id, markerType:'MANUAL', markerLabel:marker.label,
            markerAt:wallTime, previewTimeSeconds:marker.time, previewSeq:marker.seq,
            timingBasis:'software_wall_clock', phase:'manual'
          })});
          if (response.kind === 'error') throw new Error(JSON.stringify(response.payload));
          marker.persisted=Boolean(response.payload?.recordingWritten);
          marker.timeBasis='software_wall_clock';
          if (marker.persisted) this.recordingMarkerCount++;
        } catch (error) { this.exportStatus='标记写入录制失败：'+this.formatError(error); return; }
        finally { this.markerBusy=false; }
      }
      this.eegMarkers.push(marker);
      this.exportStatus=marker.persisted ? '标记已写入 BDF 和 JSONL；时间为软件事件时间' : offline ? '已添加离线标记，可导出标记 CSV' : '标记已添加到预览；如需随完整脑电保存，请先开始录制';
      this.renderWave();
    },
    removeEegMarker(id) {
      const marker=this.eegMarkers.find(m=>m.id===id);
      if (marker?.persisted) { this.exportStatus='已写入录制文件的标记不能在预览中删除'; return; }
      this.eegMarkers=this.eegMarkers.filter(m=>m.id!==id); this.renderWave();
    },
    jumpToMarker(marker) {
      if (this.eegDataMode !== 'offline') { this.exportStatus='实时标记位于 '+marker.time.toFixed(3)+' s'; return; }
      this.offlineCursorSeconds=Math.max(0,Math.min(this.offlineDuration,marker.time)); this.loadOfflineWindow();
    },
    async saveEegFiles(files) {
      this.exportBusy=true;
      try {
        if (this.hasBridge) {
          const result=await this.tauriGlobal.core.invoke('export_eeg_files',{files});
          this.exportStatus='导出成功：'+result.path;
        } else {
          for (const file of files) {
            const link=document.createElement('a');
            const url=URL.createObjectURL(new Blob([file.contents],{type:'text/plain;charset=utf-8'}));
            link.href=url; link.download=file.name; document.body.appendChild(link); link.click(); link.remove();
            setTimeout(()=>URL.revokeObjectURL(url),10000);
          }
          this.exportStatus='已触发浏览器下载';
        }
      } catch(error) { this.exportStatus='导出失败：'+this.formatError(error); }
      finally { this.exportBusy=false; }
    },
    async exportEegMarkers() {
      await this.saveEegFiles([{name:'markers.csv',contents:markerCsv(this.visibleMarkers)}]);
    },
    async exportEegSamples() {
      if(this.eegDataMode!=='offline')return this.exportRecordingBundle();
      const offline=this.eegDataMode==='offline';
      const channels=offline ? this.offlineChannels : this.waveformBuffer.channels;
      const labels=offline ? this.offlineLabels : this.waveformBuffer.labels;
      const rate=offline ? this.offlineSamplingRate : this.waveformBuffer.samplingRate;
      if (!channels.length || !rate) { this.exportStatus='当前没有可导出的脑电数据'; return; }
      const start=offline ? 0 : Math.max(0,this.liveElapsedSeconds-channels[0].length/rate);
      await this.saveEegFiles([
        {name:'eeg.csv',contents:sampleCsv(channels,labels,rate,start)},
        {name:'markers.csv',contents:markerCsv(this.visibleMarkers)},
        {name:'metadata.json',contents:JSON.stringify({source:offline ? this.offlineFileName : this.eegSourceLabel,
          samplingRate:rate, channels:labels, startSeconds:start, sampleCount:channels[0].length,
          scope:offline ? 'loaded_offline_segment_max_300s' : 'recent_preview_buffer_max_15s',
          data:offline ? 'raw_unfiltered' : 'display_only_averaged_preview', timingBasis:offline ? 'file_sample_clock' : 'received_sample_clock',
          displayFilter:this.eegDisplayFilter, displayNotch:this.eegNotch},null,2)}
      ]);
    },
    async exportRecordingBundle() {
      if (this.isRecording) { this.exportStatus='请先停止录制，再导出完整脑电与标记'; return; }
      if (!this.recordingFilePath) { this.exportStatus='请先开始并停止一次录制'; return; }
      this.exportBusy=true;
      try {
        const result=await this.tauriGlobal.core.invoke('export_recording_bundle',{filePath:this.recordingFilePath});
        this.exportStatus='完整录制包已保存：'+result.path;
      } catch(error) { this.exportStatus='录制导出失败：'+this.formatError(error); }
      finally { this.exportBusy=false; }
    },
    async openExportFolder() {
      try { await this.tauriGlobal.core.invoke('open_eeg_export_folder'); }
      catch(error) { this.exportStatus='打开导出目录失败：'+this.formatError(error); }
    },
    updateWaveformView() {
      nextTick(() => this.eegDataMode === 'offline' ? this.loadOfflineWindow() : this.renderWave());
    },
    async openOfflineEeg(event) {
      const file = event.target.files?.[0];
      if (!file) return;
      this.stopOfflinePlayback();
      this.offlineError = '';
      try {
        const parsed = await parseOfflineEegFile(file);
        this.offlineSourceFile = file;
        this.eegFocusedChannel=null;
        this.eegDataMode = 'offline';
        this.offlineFileName = file.name;
        this.offlineChannels = markRaw(parsed.channels);
        this.offlineLabels = parsed.labels;
        this.offlineSamplingRate = parsed.samplingRate;
        this.offlineDuration = parsed.duration;
        this.offlineCursorSeconds = Math.min(this.eegWindowSeconds, parsed.duration);
        this.pySamplingRate = parsed.samplingRate;
        this.pyChannelCount = parsed.channels.length;
        this.pySampleCount = 0;
        this.pyLastSeq = null;
        this.loadOfflineWindow();
      } catch (error) {
        this.offlineError = this.formatError(error);
      } finally {
        event.target.value = '';
      }
    },
    loadOfflineWindow() {
      if (!this.offlineChannels.length) return;
      const rate = this.offlineSamplingRate;
      const end = Math.min(
        this.offlineChannels[0].length,
        Math.floor(this.offlineCursorSeconds * rate),
      );
      const start = Math.max(0, end - Math.floor((this.eegWindowSeconds + 2) * rate));
      this.waveformBuffer = markRaw(createWaveformBuffer());
      this.waveformRevision++;
      this.waveformBuffer.channels = this.offlineChannels.map((channel) => channel.slice(start, end));
      this.waveformBuffer.values = this.waveformBuffer.channels[0] || [];
      this.waveformBuffer.labels = this.offlineLabels;
      this.waveformBuffer.samplingRate = rate;
      this.waveformMeta = `${this.offlineFileName} · ${this.offlineCursorSeconds.toFixed(1)} / ${this.offlineDuration.toFixed(1)} s`;
      this.renderWave();
    },
    seekOffline() {
      this.stopOfflinePlayback();
      this.loadOfflineWindow();
    },
    toggleOfflinePlayback() {
      if (this.offlinePlaying) {
        this.stopOfflinePlayback();
        return;
      }
      if (!this.offlineChannels.length) return;
      this.offlinePlaying = true;
      this.offlinePlaybackTimer = setInterval(() => {
        this.offlineCursorSeconds = Math.min(this.offlineDuration, this.offlineCursorSeconds + 0.1);
        this.loadOfflineWindow();
        if (this.offlineCursorSeconds >= this.offlineDuration) this.stopOfflinePlayback();
      }, 100);
    },
    stopOfflinePlayback() {
      if (this.offlinePlaybackTimer) clearInterval(this.offlinePlaybackTimer);
      this.offlinePlaybackTimer = null;
      this.offlinePlaying = false;
    },
    formatValue(value) {
      if (typeof value === 'number') {
        return Number.isInteger(value) ? String(value) : value.toFixed(2);
      }
      if (typeof value === 'string') {
        return value;
      }
      return '--';
    },
    formatLabel(value) {
      return typeof value === 'string' ? value : '--';
    },
    summarizeProtocolResponse(response) {
      if (response.kind === 'error') return response.payload.message || response.payload.code || '请求失败';
      if (response.payload && response.payload.engine === 'project1_online_tdca') return JSON.stringify(response.payload, null, 2);
      if (!this.isEnvelope(response)) {
        return '响应已返回';
      }

      const payload = response.payload && typeof response.payload === 'object' ? response.payload : {};
      if (response.path === '/sys/ping') {
        return payload.pong ? 'Core 在线' : 'Core 无响应';
      }
      if (response.path === '/bci/device/connect' || response.path === '/bci/device/status' || response.path === '/bci/device/reconnect') {
        return [
          payload.deviceName ? `设备 ${payload.deviceName}` : null,
          payload.status ? `状态 ${payload.status}` : '设备状态已更新',
          payload.connected ? '已连接' : '未连接',
          payload.streaming ? '推流中' : '未推流',
          payload.clientIp ? `IP ${payload.clientIp}` : null,
        ]
          .filter(Boolean)
          .join(' · ');
      }
      if (response.path === '/bci/device/disconnect') {
        return '设备已断开';
      }
      if (response.path === '/bci/stream/start') {
        return '推流已开始';
      }
      if (response.path === '/bci/stream/stop') {
        return '推流已停止';
      }
      if (response.path === '/web/mi/training/start') {
        return `MI 训练已开始 · ${payload.sessionId || '--'}`;
      }
      if (response.path === '/web/mi/training/stop') {
        return `MI 训练已停止 · ${payload.url || payload.filePath || '--'}`;
      }
      if (response.path === '/web/mi/prepare') {
        return `${payload.status || response.kind} · ${payload.message || 'MI prepare 已返回'}`;
      }
      if (response.path === '/web/mi/classify') {
        const actual = typeof payload.actualTarget === 'number' ? payload.actualTarget : payload.actualTarget ?? '--';
        const predicted = typeof payload.result === 'number' ? payload.result : payload.result ?? '--';
        const report = payload.report?.ok === false ? ` · 上报失败: ${payload.report.error || '--'}` : '';
        return `MI actual=${actual}, result=${predicted}${report}`;
      }
      if (response.path === '/web/marker/report') {
        return payload.recordingWritten === true ? '标记已写入本地录制' : '未写入：当前没有录制';
      }
      if (response.path === '/web/ssvep/classify') {
        const actual = typeof payload.actualTarget === 'number' ? payload.actualTarget : payload.actualTarget ?? '--';
        const predicted = typeof payload.result === 'number' ? payload.result : payload.result ?? '--';
        const report = payload.report?.ok === false ? ` · 上报失败: ${payload.report.error || '--'}` : '';
        return `SSVEP actual=${actual}, result=${predicted}${report}`;
      }
      return `${response.path} · ${response.kind}`;
    },
    parseFreqs(text) {
      if (typeof text !== 'string') {
        return [];
      }
      return text
        .split(',')
        .map((item) => Number(item.trim()))
        .filter((value) => Number.isFinite(value));
    },
    summarizeLogText(title, text) {
      if (typeof text !== 'string') {
        return '日志已记录';
      }

      if (this.isEegLog(title, text)) {
        return this.summarizeEegLog(title, text);
      }

      return text;
    },
    isEegLog(title, text) {
      const source = `${title}\n${text}`;
      return (
        source.includes('/bci/eeg/push') ||
        source.includes('/bci/eeg/preview') ||
        source.includes('"channelCount"') ||
        source.includes('"sampleCount"') ||
        source.includes('"samplingRate"') ||
        source.includes('"data": [[') ||
        source.includes('"data":[[')
      );
    },
    summarizeEegLog(title, text) {
      const safeMatch = (pattern) => {
        const match = text.match(pattern);
        return match ? match[1] : '--';
      };

      const seq = safeMatch(/"seq"\s*:\s*(\d+)/);
      const rate = safeMatch(/"samplingRate"\s*:\s*(\d+)/);
      const channelCount = safeMatch(/"channelCount"\s*:\s*(\d+)/);
      const sampleCount = safeMatch(/"sampleCount"\s*:\s*(\d+)/);
      return `${title} · EEG 摘要 · seq ${seq} · ${rate}Hz · ${channelCount}ch · ${sampleCount}pts`;
    },
    formatError(error) {
      if (typeof error === 'string') {
        return error;
      }
      if (error && typeof error.message === 'string') {
        return error.message;
      }
      return JSON.stringify(error);
    },
  },
}).mount('#app');
