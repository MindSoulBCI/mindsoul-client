// Select the website's supported full display channel; server/role permissions remain authoritative.
(() => {
 if(window.__mindsoulFullChannel)return;window.__mindsoulFullChannel=true;
 const channelUrl=value=>{if(value==null)return value;const u=new URL(String(value),location.href);if(u.origin===location.origin&&u.pathname.startsWith('/dashboard'))u.searchParams.set('channel','full');return u.href;};
 for(const name of ['pushState','replaceState']){const original=history[name].bind(history);history[name]=(state,title,url)=>original(state,title,channelUrl(url));}
 if(location.pathname.startsWith('/dashboard'))history.replaceState(history.state,'',channelUrl(location.href));
 document.addEventListener('click',event=>{const a=event.target?.closest?.('a[href]');if(a&&a.origin===location.origin&&a.pathname.startsWith('/dashboard'))a.href=channelUrl(a.href);},true);
})();
