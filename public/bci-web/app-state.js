import { applyRecordingEvent } from './async-control.js';
const DEBUG_LOG_INTERVAL_MS = 10000;
const debugLogTimestamps = new Map();

function shouldLogDebug(key) {
  const now = Date.now();
  const last = debugLogTimestamps.get(key) ?? 0;
  if (now - last < DEBUG_LOG_INTERVAL_MS) {
    return false;
  }
  debugLogTimestamps.set(key, now);
  return true;
}

export const DEVICE_PROFILE_CHOICES = [
  { id:'huiren_eegpro32', vendor:'慧仁创欣', model:'EEGPro 32 · USB' },
  { id:'offline_replay', vendor:'流程测试', model:'离线回放虚拟设备' },
  { id:'boruien_eeg32pro', vendor:'博瑞恩', model:'WEEGO32-D' },
  { id:'neuracle_neusenw', vendor:'博睿康（Neuracle）', model:'NeuSen W · Collect' },
  { id:'neuracle_w3_parrot32', vendor:'博睿康（Neuracle）', model:'NSM2 / Pony' },
];

// The first status can arrive after the device-list request times out during startup.
// Hydrate the selector from the active device, while preserving an operator's draft.
export function synchronizeDeviceConfiguration(state, payload) {
  const id = payload.deviceProfileId || payload.activeProfileId;
  if (!DEVICE_PROFILE_CHOICES.some(p => p.id === id) || state.deviceSelectionDirty) return;
  if (state.deviceConfigHydrated && state.selectedEegProfileId === id) return;
  state.selectedEegProfileId = id;
  const config = payload.deviceConfig || payload.activeConfig || payload.config || {};
  const normalized = { ...config };
  if (Array.isArray(normalized.channelLabels)) normalized.channelLabels = normalized.channelLabels.join(',');
  if (id === 'offline_replay' && state.replaySettings) {
    state.replaySettings = { ...state.replaySettings, ...normalized };
    state.impedanceOpen = true;
  } else if (id === 'neuracle_neusenw' && state.neusenwSettings) {
    state.neusenwSettings = { ...state.neusenwSettings, ...normalized };
  } else if (id === 'neuracle_w3_parrot32' && state.neuracleSettings) {
    state.neuracleSettings = { ...state.neuracleSettings, ...normalized };
  } else if (id === 'huiren_eegpro32' && state.huirenSettings) {
    state.huirenSettings = { ...state.huirenSettings, ...normalized };
  } else if (id === 'boruien_eeg32pro' && state.boruienSettings) {
    state.boruienSettings = { ...state.boruienSettings, ...normalized };
    state.boruienPreset = state.boruienSettings.protocolMode === 'sdk_compat' ? 'sdk_compat' : state.boruienSettings.eegByteOrder === 'little' ? 'little' : 'big';
  }
  state.deviceConfigHydrated = true;
  state.deviceConfigMessage = '当前设备已同步：' + (payload.deviceName || DEVICE_PROFILE_CHOICES.find(p => p.id === id).model);
}

export function createInitialState() {
  return {
    activeTab: 'xr',
    logs: [],
    xrDevice: null,
    xrSessionState: 'IDLE',
    pyDeviceStatus: 'disconnected',
    pyStreamFormat: 'waiting_for_data', pyDataValidated: false,
    pyConnected: false,
    pyStreaming: false,
    pyClientIp: '',
    pyError: '',
    pyLastSeq: null,
    pySamplingRate: 0,
    pyChannelCount: 0,
    pySampleCount: 0,
    pyChannelLabel: '',
    pyDataSource: '',
    pySdkVersion: '',
    pySdkUpdatedAt: '',
    pySdkPath: '',
    pyDeviceProfileId: '',
    pyDeviceName: '',
    pyCapabilities: {},
    boruienStatus: null,
  };
}

export function switchTab(state, tabKey) {
  state.activeTab = tabKey;
}

export function clearLogs(state) {
  state.logs.splice(0, state.logs.length);
}

export function summarizeXrConnection(state) {
  if (state.xrSessionState === 'ACTIVE' && state.xrDevice) {
    return `已连接 ${state.xrDevice.model} (${state.xrDevice.deviceId})`;
  }

  if (state.xrSessionState === 'CONNECTING') {
    return '连接中';
  }

  if (state.xrSessionState === 'RECONNECTING') {
    return '重连中';
  }

  if (state.xrDevice) {
    return `已发现 ${state.xrDevice.model} (${state.xrDevice.status})`;
  }

  return '未发现设备';
}

export function summarizePyConnection(state) {
  if (state.pyDeviceStatus === 'streaming') {
    return state.pyClientIp
      ? `推流中 · ${state.pyClientIp}`
      : '推流中';
  }

  if (state.pyDeviceStatus === 'connected') {
    return state.pyClientIp
      ? `设备已连接 · ${state.pyClientIp}`
      : '设备已连接';
  }

  if (state.pyDeviceStatus === 'connecting') {
    return '设备连接中';
  }

  if (state.pyDeviceStatus === 'error') {
    return state.pyError ? `设备异常 · ${state.pyError}` : '设备异常';
  }

  return '设备未连接';
}

export function applyPyProtocolMessage(state, message) {
  if (!message || typeof message !== 'object') {
    return;
  }

  const payload = message.payload && typeof message.payload === 'object'
    ? message.payload
    : {};

  if (message.kind === 'error') return;
  if ('diagnosticPreview' in payload) state.diagnosticPreview = payload.diagnosticPreview === true;
  if (payload.contactOverride && typeof payload.contactOverride === 'object') {
    state.contactOverrideEnabled = payload.contactOverride.enabled === true;
    state.contactOverrideConfirmedAt = Number(payload.contactOverride.confirmedAt) || 0;
  }
  if (payload.displayFilter && typeof payload.displayFilter === 'object') {
    state.liveDisplayFilterApplied = payload.displayFilter.band;
    state.liveDisplayNotchApplied = Number(payload.displayFilter.notch) || 0;
  }
  if ('boruien' in payload) state.boruienStatus = payload.boruien;
  if ('huiren' in payload) state.huirenStatus = payload.huiren;
  if ('sdkPendingOperation' in payload) state.pySdkPendingOperation = payload.sdkPendingOperation === true;
  if ('contactReadFaulted' in payload) state.pyContactReadFaulted = payload.contactReadFaulted === true;

  if (message.path.startsWith('/bci/device/') || ['/bci/recording/started', '/bci/recording/stopped'].includes(message.path) || (message.path.startsWith('/bci/replay/') && 'status' in payload)) {
    synchronizeDeviceConfiguration(state, payload);
    if ('replay' in payload) state.replayState = payload.replay;
    applyRecordingEvent(state, message);
    if (shouldLogDebug(`applyPyProtocolMessage:${message.path}`)) {
      console.log('[DEBUG] applyPyProtocolMessage:', message.path, payload);
    }
    if ('streamFormat' in payload && payload.streamFormat) state.pyStreamFormat = payload.streamFormat;
    if ('dataValidated' in payload) state.pyDataValidated = Boolean(payload.dataValidated);
    if ('externalContactVerified' in payload) state.externalContactVerified = Boolean(payload.externalContactVerified);
    if ('externalContactModeExited' in payload) state.ponyModeExited = Boolean(payload.externalContactModeExited);
    if ('contactQuality' in payload) {
      const quality = payload.contactQuality;
      if (quality) {
        state.impedanceDiagnostics = quality.diagnostics || null;
        state.impedanceChannels = quality.channels || [];
        state.impedanceSummary = quality.summary;
        state.impedanceUpdatedAt = quality.updatedAt;
        state.contactStableReadings = quality.stableReadings || 0;
      } else {
        state.impedanceDiagnostics = null;
        state.impedanceChannels = [];
        state.impedanceSummary = { total: 0, good: 0, acceptable: 0, poor: 0, unknown: 0, passed: false };
        state.impedanceUpdatedAt = 0;
        state.contactStableReadings = 0;
      }
      state.contactNow = Date.now();
    }
    state.pyDeviceStatus =
      typeof payload.status === 'string' ? payload.status : state.pyDeviceStatus;
    state.pyConnected =
      typeof payload.connected === 'boolean' ? payload.connected : state.pyConnected;
    state.pyStreaming =
      typeof payload.streaming === 'boolean' ? payload.streaming : state.pyStreaming;
    state.pyClientIp =
      typeof payload.clientIp === 'string' ? payload.clientIp : '';
    state.pyError =
      typeof payload.error === 'string' ? payload.error : '';
    if (typeof payload.dataSource === 'string') state.pyDataSource=payload.dataSource;
    state.pySdkVersion =
      typeof payload.sdkVersion === 'string' ? payload.sdkVersion : '';
    state.pySdkUpdatedAt =
      typeof payload.sdkUpdatedAt === 'string' ? payload.sdkUpdatedAt : '';
    state.pySdkPath =
      typeof payload.sdkPath === 'string' ? payload.sdkPath : '';
    state.pyDeviceProfileId =
      typeof payload.deviceProfileId === 'string' ? payload.deviceProfileId : state.pyDeviceProfileId;
    state.pyDeviceName =
      typeof payload.deviceName === 'string' ? payload.deviceName : state.pyDeviceName;
    state.pyCapabilities =
      payload.capabilities && typeof payload.capabilities === 'object'
        ? payload.capabilities
        : state.pyCapabilities;
    state.pySamplingRate =
      typeof payload.samplingRate === 'number' ? payload.samplingRate : state.pySamplingRate;
    state.pyChannelCount =
      typeof payload.channelCount === 'number' ? payload.channelCount : state.pyChannelCount;
    return;
  }

  if (message.path === '/bci/stream/start') {
    state.pyStreaming = payload.streaming !== false && (!payload.status || payload.status === 'streaming');
    state.pyDeviceStatus = state.pyStreaming ? 'streaming' : (payload.status || state.pyDeviceStatus);
    state.pyConnected = payload.connected !== undefined ? Boolean(payload.connected) : state.pyConnected || state.pyStreaming;
    state.pyError = '';
    return;
  }

  if (message.path === '/bci/stream/stop') {
    state.pyDeviceStatus = state.pyConnected ? 'connected' : 'disconnected';
    state.pyStreaming = false;
    state.pyError = '';
    return;
  }

  if (message.path === '/bci/eeg/preview') {
    state.pyLastSeq = typeof payload.seq === 'number' ? payload.seq : state.pyLastSeq;
    state.pySamplingRate =
      typeof payload.samplingRate === 'number' ? payload.samplingRate : state.pySamplingRate;
    state.pyChannelCount =
      typeof payload.channelCount === 'number' ? payload.channelCount : state.pyChannelCount;
    state.pySampleCount =
      typeof payload.sampleCount === 'number' ? payload.sampleCount : state.pySampleCount;
    state.pyChannelLabel =
      Array.isArray(payload.channelLabels) && typeof payload.channelLabels[0] === 'string'
        ? payload.channelLabels[0]
        : state.pyChannelLabel;
    const shape = Array.isArray(payload.shape) ? payload.shape.join(' x ') : '--';
    state.waveformMeta =
      '最近帧 #' +
      (state.pyLastSeq ?? '--') +
      ' · ' +
      (state.pySamplingRate || '--') +
      'Hz' +
      ' · ' +
      (state.pyChannelCount || '--') +
      'ch' +
      ' · ' +
      (state.pyChannelLabel || '--') +
      ' · ' +
      '样本 ' +
      state.pySampleCount +
      ' · 形状 ' +
      shape;
  }
}
