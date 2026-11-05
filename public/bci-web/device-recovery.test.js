import { beforeAll, expect, it, vi } from 'vitest';
import { deviceRecoveryMixin } from './device-recovery.js';
let options;
beforeAll(async()=>{
  globalThis.Vue={createApp(value){options=value;return{mount(){}};}};
  await import('./app.js');
});
function state(extra={}){
 const s={...deviceRecoveryMixin.data(),eegStage:'device',pyDeviceStatus:'error',pySdkPendingOperation:true,
   boruienSettings:{samplingRate:2000},stopImpedanceMonitor:vi.fn(),resetImpedanceState:vi.fn(),
   tauriGlobal:{core:{invoke:vi.fn().mockResolvedValue('ok')}},...extra};
 s.recoverDeviceConnection=()=>deviceRecoveryMixin.methods.recoverDeviceConnection.call(s);return s;
}
it('terminates the poisoned SDK process before starting another, while keeping settings',async()=>{
 const s=state();await s.recoverDeviceConnection();
 expect(s.tauriGlobal.core.invoke.mock.calls.map(c=>c[0])).toEqual(['stop_python_sidecar_stream','start_python_sidecar_stream']);
 expect(s.boruienSettings.samplingRate).toBe(2000);expect(s.pyDeviceStatus).toBe('disconnected');
 expect(s.pySdkPendingOperation).toBe(false);expect(s.deviceSelectionDirty).toBe(true);
});
it.each([{isRecording:true},{recordingUnknown:true},{pyStreaming:true},{miWB:{active:true}},{ssvepBusy:true}])('does not restart an active or unconfirmed recording/training process: %j',async extra=>{
 const s=state(extra);await expect(s.recoverDeviceConnection()).rejects.toThrow('停止');
 expect(s.tauriGlobal.core.invoke).not.toHaveBeenCalled();
});
it('keeps retry available after process restart failure',async()=>{
 const s=state();s.tauriGlobal.core.invoke.mockRejectedValueOnce(new Error('stop failed'));
 await expect(s.recoverDeviceConnection()).rejects.toThrow('stop failed');
 expect(s.connectionRecovering).toBe(false);expect(s.connectionRetryRequired).toBe(true);
});
it('reconfigures and connects successfully after an earlier SDK timeout',async()=>{
 const s=state({hasBridge:true,formatError:e=>e.message,
   startStream:vi.fn().mockResolvedValue(true),applyDeviceConfiguration:vi.fn().mockResolvedValue(true),requestProtocol:vi.fn(async()=>{s.pyConnected=true;s.pyDeviceStatus='connected';return {kind:'response'};})});
 await options.methods.connectPyDevice.call(s);
 expect(s.applyDeviceConfiguration).toHaveBeenCalledOnce();expect(s.eegStage).toBe('acquisition');expect(s.startStream).toHaveBeenCalledWith(false);expect(s.connectBusy).toBe(false);
});
it('ignores a delayed Python status response from the replaced process',async()=>{
 let reply;const s=state({connectionEpoch:1,tauriGlobal:{core:{invoke:()=>new Promise(resolve=>{reply=resolve;})}},createEnvelope:()=>({})});
 const callback=vi.fn();const pending=options.methods.requestProtocol.call(s,'py','/bci/device/status',{},callback);
 s.connectionEpoch++;reply({kind:'response',path:'/bci/device/status',payload:{status:'connected',connected:true}});
 expect(await pending).toBe(null);expect(s.pyConnected).not.toBe(true);
});

it('retains Huiren zero-byte failure instead of hiding it behind a generic reconnect message',async()=>{
 const s=state({hasBridge:true,isHuiren:true,pyDeviceStatus:'disconnected',pySdkPendingOperation:false,pyConnected:false,
  applyDeviceConfiguration:vi.fn().mockResolvedValue(true),
  requestProtocol:vi.fn(async()=>{s.pyDeviceStatus='error';s.pyError='COM5：未收到任何串口字节（接收 0 字节）';return {kind:'response'};}),
  formatError:e=>e.message});
 await options.methods.connectPyDevice.call(s);
 expect(s.workflowError).toContain('接收 0 字节');expect(s.connectionRetryRequired).toBe(true);
 expect(s.tauriGlobal.core.invoke).not.toHaveBeenCalled();
});
