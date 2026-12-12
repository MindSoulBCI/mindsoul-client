import {it,expect,vi} from 'vitest'
import fs from 'node:fs'
import vm from 'node:vm'
import {webcrypto} from 'node:crypto'
function setup(data,reportFails=false){
 const fetch=vi.fn(async()=>Response.json(data))
 const invoke=vi.fn(async(command)=>{
  if(command==='prepare_model_usage')return {usageMode:'meter',billingEnabled:true}
  if(command==='report_model_usage'){
   if(reportFails)throw Error('BrainToken余额不足')
   return {usage_record_id:'window-1',brain_token_usage:{available:true,billable_brain_tokens:1024},brain_token_billing:{applied:true,amount:1024,billingEnabled:true}}
  }
  throw Error('Unexpected command '+command)
 })
 const ctx={window:{fetch,__TAURI__:{core:{invoke}}},location:{href:'https://mindsoul.cn/dashboard'},URL,Request,Response,Headers,crypto:webcrypto}
 vm.runInNewContext(fs.readFileSync(new URL('./platform-usage.js',import.meta.url),'utf8'),ctx)
 return {ctx,invoke,fetch}
}
const usage={available:true,channel_count:32,sampling_rate_hz:1000,valid_samples:4000,billable_brain_tokens:1024}
it('raw model result uses normal account settlement',async()=>{
 const {ctx,invoke}=setup({label:'neutral',brain_token_usage:usage})
 const result=await(await ctx.window.fetch('/emotion/predict',{method:'POST'})).json()
 expect(result.brain_token_billing).toMatchObject({applied:true,amount:1024,billingEnabled:true})
 expect(invoke.mock.calls[1][1].usage).toMatchObject({validSamples:4000,usageMode:'meter'})
})
it.each([{}, {brain_token_usage:usage}])('missing metadata or rejected settlement cannot return free success',async(meta)=>{
 const {ctx}=setup({label:'neutral',...meta},true)
 await expect(ctx.window.fetch('/emotion/predict',{method:'POST'})).rejects.toThrow()
})
it('settled gateway results are reused without double debit or sample bypass',async()=>{
 const {ctx,invoke,fetch}=setup({usage_record_id:'server-one',brain_token_billing:{billingEnabled:true,applied:true,amount:1024}})
 const result=await(await ctx.window.fetch('/model-gateway/predict/sample/1',{method:'POST'})).json()
 expect(fetch).toHaveBeenCalledOnce()
 expect(invoke.mock.calls.map(c=>c[0])).toEqual(['prepare_model_usage'])
 expect(result.brain_token_billing.amount).toBe(1024)
})
it('wallet debit endpoint is no longer replaced by a fake success',async()=>{
 const {ctx,invoke,fetch}=setup({code:200})
 await ctx.window.fetch('/api/brain-token/internal/consume',{method:'POST'})
 expect(fetch).toHaveBeenCalledOnce();expect(invoke).not.toHaveBeenCalled()
})
it('wallet and usage history queries are passed through',async()=>{
 const {ctx,invoke,fetch}=setup({code:200})
 await ctx.window.fetch('/api/brain-token/wallet',{method:'POST'})
 await ctx.window.fetch('/api/brain-token/model-usage/history',{method:'GET'})
 expect(fetch).toHaveBeenCalledTimes(2);expect(invoke).not.toHaveBeenCalled()
})
it('an enabled but unconfirmed gateway receipt cannot trigger a second debit',async()=>{
 const {ctx,invoke}=setup({usage_record_id:'server-one',brain_token_usage:usage,brain_token_billing:{billingEnabled:true,applied:false}})
 await expect(ctx.window.fetch('/model-gateway/predict',{method:'POST'})).rejects.toThrow('Token 结算未确认')
 expect(invoke.mock.calls.map(c=>c[0])).toEqual(['prepare_model_usage'])
})
it('a zero-billable receipt is accepted without another settlement',async()=>{
 const {ctx,invoke}=setup({usage_record_id:'server-zero',brain_token_billing:{billingEnabled:true,mode:'no_billable_usage',amount:0}})
 await ctx.window.fetch('/model-gateway/predict',{method:'POST'})
 expect(invoke.mock.calls.map(c=>c[0])).toEqual(['prepare_model_usage'])
})
