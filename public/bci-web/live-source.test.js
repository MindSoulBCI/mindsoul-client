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

it('accepts native Boruien ADC identities in supported decoding configurations',()=>{
  for(const byteOrder of ['big','little']) for(const encoding of ['signed','offset_binary']) for(const voltage of ['0.1','4.5','5.0','10.0']) {
    const payload={dataSource:`boruien108:${byteOrder}:big:${encoding}:${voltage}:24`,channelCount:32,sourceSamplingRate:2000};
    expect(acceptsHardwareFrame('boruien_eeg32pro',payload)).toBe(true);
    expect(acceptsHardwareFrame('huiren_eegpro32',payload)).toBe(false);
    expect(acceptsHardwareFrame('neuracle_w3_parrot32',payload)).toBe(false);
  }
});
it('does not treat sync, malformed identities or wrong geometry as amplifier EEG',()=>{
  for(const source of ['boruien_syncbox','boruien108','boruien108:anything','boruien108:big:big:signed:5:7','boruien108:big:big:signed:100:24','boruien108:big:big:signed:0:24','boruien108:big:big:signed:5:24:replay']) expect(acceptsHardwareFrame('boruien_eeg32pro',{dataSource:source})).toBe(false);
  const p={dataSource:'boruien108:big:big:signed:5.0:24'};
  expect(acceptsHardwareFrame('boruien_eeg32pro',{...p,channelCount:3})).toBe(false);
  expect(acceptsHardwareFrame('boruien_eeg32pro',{...p,sourceSamplingRate:1000})).toBe(false);
});
