import { describe, expect, it } from 'vitest';

import {
  clearLogs,
  createInitialState,
  summarizePyConnection,
  applyPyProtocolMessage,
  summarizeXrConnection,
  switchTab,
} from './app-state.js';

describe('bci-web app state', () => {
  it('switches horizontal tabs by key', () => {
    const state = createInitialState();

    switchTab(state, 'eeg');

    expect(state.activeTab).toBe('eeg');
  });

  it('summarizes xr connection using discovery and session state', () => {
    expect(
      summarizeXrConnection({
        xrDevice: {
          deviceId: 'xr-1',
          model: 'Quest Demo',
          status: 'idle',
        },
        xrSessionState: 'ACTIVE',
      }),
    ).toContain('已连接');
  });

  it('clears all logs from the log tab', () => {
    const state = createInitialState();
    state.logs.push({ title: '/sys/ping', text: 'ok' });

    clearLogs(state);

    expect(state.logs).toEqual([]);
  });

  it('summarizes py connection using device and stream state', () => {
    expect(
      summarizePyConnection({
        pyDeviceStatus: 'streaming',
        pyClientIp: '192.168.1.8',
      }),
    ).toContain('推流中');
  });

  it('applies device status and eeg preview protocol messages', () => {
    const state = {
      ...createInitialState(),
      streamResultText: '等待 EEG 推流...',
      waveformMeta: '等待 EEG 数据...',
    };

    applyPyProtocolMessage(state, {
      path: '/bci/device/connected',
      payload: {
        status: 'connected',
        connected: true,
        streaming: false,
        clientIp: '192.168.1.9',
        error: null,
      },
    });

    expect(state.pyDeviceStatus).toBe('connected');
    expect(state.pyClientIp).toBe('192.168.1.9');

    applyPyProtocolMessage(state, {
      path: '/bci/eeg/preview',
      payload: {
        seq: 7,
        samplingRate: 100,
        channelCount: 32,
        sampleCount: 50,
        shape: [32, 50],
        channelLabels: ['FP2', 'AF2'],
      },
    });

    expect(state.pyLastSeq).toBe(7);
    expect(state.pySamplingRate).toBe(100);
    expect(state.pyChannelCount).toBe(32);
    expect(state.pySampleCount).toBe(50);
    expect(state.pyChannelLabel).toBe('FP2');
    expect(state.waveformMeta).toContain('最近帧 #7');
    expect(state.waveformMeta).toContain('100Hz');
  });

  it('derives py state from direct stream start and stop responses', () => {
    const state = {
      ...createInitialState(),
      pyDeviceStatus: 'connected',
      pyConnected: true,
      pyStreaming: false,
    };

    applyPyProtocolMessage(state, {
      path: '/bci/stream/start',
      payload: {},
    });

    expect(state.pyDeviceStatus).toBe('streaming');
    expect(state.pyStreaming).toBe(true);

    applyPyProtocolMessage(state, {
      path: '/bci/stream/stop',
      payload: {},
    });

    expect(state.pyDeviceStatus).toBe('connected');
    expect(state.pyStreaming).toBe(false);
  });
});
