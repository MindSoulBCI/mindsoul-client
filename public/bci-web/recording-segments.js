export const recordingSegmentsMixin = {
  data() { return { recordingSegments: [], recordingSelection: [], segmentsBusy: false, segmentsLoaded: false, segmentsError: '' }; },
  computed: {
    allSegmentsSelected() { return this.recordingSegments.length > 0 && this.recordingSegments.every(s => this.recordingSelection.includes(s.recordingId)); },
  },
  mounted() { if (this.hasBridge) this.loadRecordingSegments(); },
  watch: {
    deviceProfilesReady(ready) { if (ready) this.loadRecordingSegments(); },
    isRecording(value, old) { if (old && !value) this.loadRecordingSegments(); },
  },
  methods: {
    async segmentRequest(action, payload = {}) {
      const r = await this.tauriGlobal.core.invoke('protocol_request', {message: this.createEnvelope('py', '/bci/recording/' + action, payload)});
      if (r.kind === 'error') throw Error(r.payload?.message || '录制操作失败');
      return r.payload;
    },
    async loadRecordingSegments() {
      if (!this.hasBridge || this.segmentsBusy) return;
      this.segmentsBusy = true;
      try {
        const r = await this.segmentRequest('list');
        this.recordingSegments = r.segments || [];
        const available = new Set(this.recordingSegments.map(s => s.recordingId));
        this.recordingSelection = this.recordingSelection.filter(id => available.has(id));
        this.segmentsError = ''; this.segmentsLoaded = true;
      } catch (e) { this.segmentsError = this.formatError(e); }
      finally { this.segmentsBusy = false; }
    },
    toggleAllSegments() { this.recordingSelection = this.allSegmentsSelected ? [] : this.recordingSegments.map(s => s.recordingId); },
    async exportSegments(ids) {
      if (this.exportBusy || !ids?.length) return;
      this.exportBusy = true; this.exportStatus = '正在导出…';
      try {
        const r = await this.segmentRequest('export', {recordingIds: [...ids]});
        this.exportStatus = '已导出 ' + r.segmentCount + ' 段：' + r.path;
      } catch (e) { this.exportStatus = '导出失败：' + this.formatError(e); }
      finally { this.exportBusy = false; }
    },
    segmentDate(ms) { return new Date(ms).toLocaleString('zh-CN', {hour12:false}); },
    segmentDuration(s) { const seconds = Number(s.signalDurationSeconds ?? s.durationMs / 1000) || 0; return seconds.toFixed(1) + ' s'; },
    segmentSize(bytes) { return bytes < 1024*1024 ? (bytes/1024).toFixed(1)+' KB' : (bytes/(1024*1024)).toFixed(2)+' MB'; },
  },
};
