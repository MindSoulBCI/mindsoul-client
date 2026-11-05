// The deadline is registered before dispatch; state remains backend-confirmed.
export function withDeadline(request, milliseconds = 12000) {
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('操作超时，录制状态待确认')), milliseconds);
  });
  const response = Promise.resolve().then(() => typeof request === 'function' ? request() : request);
  return Promise.race([response, deadline]).finally(() => clearTimeout(timer));
}
export function applyRecordingState(state, result, confirmedAt = Date.now()) {
  state.isRecording = Boolean(result.manualRecording ?? result.recording);
  state.recordingUnknown = false;
  state.recordingConfirmedAt = confirmedAt;
  if (result.filePath || result.manualFilePath || result.artifact?.filePath)
    state.recordingFilePath = result.filePath || result.manualFilePath || result.artifact.filePath;
  if (result.startedAt || result.manualStartedAt)
    state.recordingStartTime = result.startedAt || result.manualStartedAt;
}
export function beginRecordingCommand(state, operation) {
  state.recordingCommandVersion = (state.recordingCommandVersion || 0) + 1;
  state.recordingBusy = true;
  state.recordingOperation = operation;
  return state.recordingCommandVersion;
}
export function confirmRecordingCommand(state, version, result) {
  if (version !== state.recordingCommandVersion || version <= (state.recordingConfirmedVersion || 0)) return false;
  applyRecordingState(state, result);
  state.recordingConfirmedVersion = version;
  state.recordingBusy = false;
  state.recordingOperation = '';
  return true;
}
export function applyRecordingEvent(state, message) {
  const isRecordingEvent = ['/bci/recording/started', '/bci/recording/stopped'].includes(message.path);
  const result = message.payload?.recordingStatus || (isRecordingEvent && 'manualRecording' in (message.payload || {}) ? message.payload : null);
  if (!result || Number(message.ts || 0) < Number(state.recordingConfirmedAt || 0)) return false;
  const manual = Boolean(result.manualRecording);
  const explicit = message.path === (manual ? '/bci/recording/started' : '/bci/recording/stopped');
  const matchesCommand = explicit && state.recordingBusy && manual === (state.recordingOperation === 'start');
  if (state.recordingBusy && !matchesCommand) return false;
  applyRecordingState(state, result, Number(message.ts) || Date.now());
  if (matchesCommand) {
    state.recordingConfirmedVersion = state.recordingCommandVersion;
    state.recordingBusy = false;
    state.recordingOperation = '';
  }
  state.streamResultText = manual ? '录制中' : '录制已停止';
  if (!manual) state.exportStatus = '已保存';
  return true;
}
