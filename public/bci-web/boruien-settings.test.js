import {describe,it,expect} from 'vitest';
import {boruienDefaults,applyBoruienPreset} from './boruien-settings.js';
import {createInitialState,applyPyProtocolMessage} from './app-state.js';
describe('Boruien protocol selection',()=>{
  it('defaults to documented amplifier transport and supports explicit endianness',()=>{
    const c=boruienDefaults('C3,C4');expect(c.protocolMode).toBe('tcp108');expect(c.samplingRate).toBe(2000);
    const little=applyBoruienPreset({...c,amplifierIP:'192.168.1.8'},'little');
    expect(little.eegByteOrder).toBe('little');expect(little.sequenceByteOrder).toBe('little');expect(little.amplifierIP).toBe('192.168.1.8');
    expect(applyBoruienPreset(c,'sdk_compat').protocolMode).toBe('sdk_compat');expect(c.protocolMode).toBe('tcp108');
  });
  it('hydrates distinct amplifier and sync status without changing another device',()=>{
    const s=createInitialState();const status={stats:{eegFrames:10,syncFrames:20},peers:[{ip:'192.168.1.6',kind:'sync'}]};
    applyPyProtocolMessage(s,{path:'/bci/device/status',payload:{boruien:status}});
    expect(s.boruienStatus).toEqual(status);
  });
});
