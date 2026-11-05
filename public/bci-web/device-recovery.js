// Only the idle acquisition sidecar is restarted; the desktop and draft device settings stay open.
export const deviceRecoveryMixin = {
  data() { return { connectionRecovering: false, connectionRetryRequired: false, connectionEpoch: 0 }; },
  methods: {
    async recoverDeviceConnection() {
      if (this.connectionRecovering) throw new Error('连接恢复中');
      if (this.huirenBusy || this.isRecording || this.recordingBusy || this.recordingUnknown || this.pyStreaming || this.miWB?.active || this.legacyMiActive || this.ssvepBusy || this.ssvepArchiveBusy || this.ssvepStimulusOpen || this.miBusy)
        throw new Error('请先停止录制和训练');
      this.connectionRecovering = true;
      this.connectionEpoch = (this.connectionEpoch || 0) + 1;
      this.stopImpedanceMonitor();
      // Preserve the selected profile and its unsaved form through startup status messages.
      this.deviceSelectionDirty = true;
      try {
        await this.tauriGlobal.core.invoke('stop_python_sidecar_stream');
        this.pyDeviceStatus = 'disconnected'; this.pyConnected = false; this.pyStreaming = false;
        this.pyError = ''; this.pySdkPendingOperation = false; this.pyContactReadFaulted = false;
        this.eegStage = 'device'; this.resetImpedanceState();
        await this.tauriGlobal.core.invoke('start_python_sidecar_stream');
        this.connectionRetryRequired = false;
      } catch (error) {
        this.connectionRetryRequired = true;
        throw error;
      } finally { this.connectionRecovering = false; }
    },
  },
};
