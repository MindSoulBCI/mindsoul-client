import {expect,it} from 'vitest';
import {acceptsHardwareFrame} from './live-source.js';
it('does not accept simulated, replayed, unlabelled or cross-device frames as live hardware',()=>{
  for(const source of ['simulator','virtual_replay_demo','offline_replay','huiren_eegpro32',undefined]) expect(acceptsHardwareFrame('boruien_eeg32pro',{dataSource:source})).toBe(false);
  expect(acceptsHardwareFrame('boruien_eeg32pro',{dataSource:'boruien_eeg32pro'})).toBe(true);
  expect(acceptsHardwareFrame('neuracle_w3_parrot32',{dataSource:'neuracle_nsm2_transferred_eeg'})).toBe(true);
});
it('keeps explicit offline replay separate and available',()=>{
  expect(acceptsHardwareFrame('offline_replay',{dataSource:'virtual_replay_demo'})).toBe(true);
});
