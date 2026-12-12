window.addEventListener('message',event=>{
 if(event.source!==window||event.origin!==location.origin||event.data?.type!=='mindsoul-bridge-request')return;
 const {id,route,body,token}=event.data;
 chrome.runtime.sendMessage({route,body,token}).then(result=>window.postMessage({type:'mindsoul-bridge-reply',id,...result},location.origin)).catch(e=>window.postMessage({type:'mindsoul-bridge-reply',id,ok:false,error:e.message},location.origin));
});
