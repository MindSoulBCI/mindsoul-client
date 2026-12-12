(()=>{
 if(window.__TAURI__?.core?.invoke)return;
 const waiting=new Map(),listeners=new Map();let seq=0,polling=false;
 const token=()=>{const raw=localStorage.getItem('authToken')||'';return raw.replace(/^Bearer\s+/i,'');};
 function request(route,body){return new Promise((resolve,reject)=>{
  const id=crypto.randomUUID(),timer=setTimeout(()=>{waiting.delete(id);reject(new Error('脑机客户端响应超时'));},route==='invoke'?245000:12000);
  waiting.set(id,{resolve,reject,timer});window.postMessage({type:'mindsoul-bridge-request',id,route,body,token:token()},location.origin);
 });}
 window.addEventListener('message',event=>{
  if(event.source!==window||event.origin!==location.origin||event.data?.type!=='mindsoul-bridge-reply')return;
  const p=waiting.get(event.data.id);if(!p)return;waiting.delete(event.data.id);clearTimeout(p.timer);
  if(event.data.ok)p.resolve(event.data.data);else p.reject(new Error(event.data.error||'客户端连接失败'));
 });
 async function poll(){
  if(polling||!listeners.size)return;polling=true;
  try{const result=await request('events',{since:seq});seq=result.seq;for(const event of result.events||[])for(const handler of listeners.get(event.eventName)||[])try{handler({payload:event.payload});}catch{}}
  catch{}finally{polling=false;}
 }
 const api={core:{invoke:async(command,args={})=>{
  const result=await request('invoke',{command,args});return result.data;
 }},event:{listen:async(name,handler)=>{
  if(!listeners.has(name))listeners.set(name,new Set());listeners.get(name).add(handler);return()=>{listeners.get(name)?.delete(handler);if(!listeners.get(name)?.size)listeners.delete(name);};
 }}};
 let probing=false;
 async function probe(){
  if(probing||window.__TAURI__||!token())return;probing=true;
  try{const id='browser-probe-'+crypto.randomUUID();const result=await request('invoke',{command:'protocol_request',args:{message:{id,replyTo:null,source:'web',target:'core',kind:'request',path:'/sys/ping',ts:Date.now(),payload:{}}}});
   if(result.data?.payload?.pong===true)window.__TAURI__=api;
  }catch{}finally{probing=false;}
 }
 probe();setInterval(probe,1000);setInterval(poll,300);
})();
