const physicalSources = {
  boruien_eeg32pro: 'boruien_eeg32pro',
  huiren_eegpro32: 'huiren_eegpro32',
  neuracle_neusenw: 'neuracle_neusenw',
 neuracle_w3_parrot32: 'neuracle_nsm2_transferred_eeg',
};
export const LIVE_SOURCE_MISMATCH_MESSAGE = '未显示来源不匹配的数据，请确认使用真实设备模式启动';

export function isHardwareProfile(profile) { return Object.hasOwn(physicalSources, profile); }
export function isBoruien108Source(source) {
  if (typeof source !== 'string') return false;
  // Backend identity includes the selected ADC configuration so calibration/model
  // compatibility stays separate from the physical device family used for display.
  const m = /^boruien108:(big|little):(big|little):(signed|offset_binary):(\d+(?:\.\d+)?):(1|2|4|6|8|12|24)$/.exec(source);
  return !!m && Number(m[4]) >= 0.1 && Number(m[4]) <= 10;
}
export function acceptsHardwareFrame(profile, payload) {
  if (!isHardwareProfile(profile)) return true;
  if (payload?.dataSource === physicalSources[profile]) return true;
  if (profile !== 'boruien_eeg32pro' || !isBoruien108Source(payload?.dataSource)) return false;
  if (payload.channelCount !== undefined && Number(payload.channelCount) !== 32) return false;
  if (payload.sourceSamplingRate !== undefined && Number(payload.sourceSamplingRate) !== 2000) return false;
  if (Array.isArray(payload.data) && payload.data.length !== 32) return false;
  return true;
}
