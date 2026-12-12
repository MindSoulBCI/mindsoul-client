import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {taskIntegrationMixin,receiptSummary} from './task-catalog.js';
const read=p=>readFileSync(p,'utf8');
test('formal metering cannot switch to test mode',()=>{
 assert.equal(taskIntegrationMixin.computed.currentUsageMode(),'meter');
 const s=read('src-tauri/src/model_usage.rs');
 assert.match(s,/usage_mode!="meter"/);
 assert.match(s,/billingEnabled/);
 const side=read('src-tauri/src/python_sidecar.rs');
 assert.match(side,/preflight\(&app\)/);
 assert.match(side,/queue_usage/);
 assert.doesNotMatch(side,/payload\["usageMode"\]\s*=\s*serde_json::json!\("test"\)/);
 assert.match(side,/image32\/sample/);
});
test('only confirmed settlement is displayed as paid',()=>{
 assert.match(receiptSummary({brain_token_usage:{available:true},brain_token_billing:{billingEnabled:true,applied:true,amount:12}}),/12/);
 assert.equal(receiptSummary({brain_token_usage:{available:false,message:'余额不足'}}),'余额不足');
 assert.equal(receiptSummary({brain_token_billing:{applied:true,billingEnabled:false}}),'等待 Token 结算');
});
test('new image32 channel handling has not been replaced by old code',()=>{
 const s=read('bci-py/bci_py/remote_models.py');
 assert.match(s,/physicalChannelCount/);
 assert.match(s,/model_input_usage/);
 const im=read('bci-py/bci_py/image32.py');
 assert.match(im,/AFZ_FALLBACKS/);
 assert.match(im,/len\(set\(selected\)\)/);
});
