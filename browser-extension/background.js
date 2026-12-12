chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
 if(!['https://mindsoul.cn/','http://localhost:3012/','http://127.0.0.1:3012/'].some(origin=>sender.url?.startsWith(origin))||!['invoke','events'].includes(message?.route))return;
 (async()=>{
  try{
   const response=await fetch('http://127.0.0.1:18765/'+message.route,{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+message.token,'X-Mindsoul-Page-Origin':new URL(sender.url).origin},body:JSON.stringify(message.body),signal:AbortSignal.timeout(message.route==='invoke'?240000:10000)});
   if(!response.ok)throw new Error((await response.text())||'客户端连接失败');
   sendResponse({ok:true,data:await response.json()});
  }catch(e){sendResponse({ok:false,error:e.message||'请启动 Mindsoul 客户端'});}
 })();return true;
});
