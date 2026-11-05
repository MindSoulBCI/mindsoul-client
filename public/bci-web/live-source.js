const physicalSources = {
  boruien_eeg32pro: 'boruien_eeg32pro',
  huiren_eegpro32: 'huiren_eegpro32',
  neuracle_w3_parrot32: 'neuracle_nsm2_transferred_eeg',
};
export function isHardwareProfile(profile) { return Object.hasOwn(physicalSources, profile); }
export function acceptsHardwareFrame(profile, payload) {
  return !isHardwareProfile(profile) || payload?.dataSource === physicalSources[profile];
}
