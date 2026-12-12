// The live website owns all main-window content. This isolated launcher is the
// only local UI added to it; no EEG panels, route overrides, or global CSS.
(() => {
  if (window.__bciEntryInstalled) return;
  window.__bciEntryInstalled = true;
  function install() {
    if (!document.body || document.getElementById('bci-web-entry')) return;
    const host = document.createElement('div');
    host.id = 'bci-web-entry';
    host.style.cssText = 'position:fixed;right:24px;bottom:24px;width:76px;height:76px;z-index:2147483000;';
    const shadow = host.attachShadow({mode:'open'});
    const style = document.createElement('style');
    style.textContent = 'button{width:76px;height:76px;border:2px solid #fff;border-radius:50%;background:linear-gradient(135deg,#0284c7,#6366f1);box-shadow:0 5px 24px #0369a160;color:#fff;font:600 15px/1.25 "Microsoft YaHei",system-ui,sans-serif;cursor:pointer;display:grid;place-content:center;gap:2px;transition:transform .15s,box-shadow .15s}button:hover{transform:translateY(-3px);box-shadow:0 8px 28px #0369a180}button:active{transform:scale(.96)}button:focus-visible{outline:3px solid #38bdf8;outline-offset:3px}button:disabled{opacity:.7;cursor:wait}';
    const button = document.createElement('button');
    button.type = 'button'; button.setAttribute('aria-label','BCI Web');
    button.innerHTML = '<span>BCI</span><span>Web</span>';
    button.onclick = async () => {
      if (!window.__TAURI__?.core || button.disabled) return;
      button.disabled = true;
      try {
        const url = new URL(window.__bciWebEntryPath || 'bci-web/index.html', 'https://bci.local/');
        const snapshot = await window.__TAURI__.core.invoke('desktop_web_session');
        if (!snapshot.token) throw new Error('请先登录客户端');
        const token = snapshot.token;
        url.searchParams.set('backendBaseUrl', snapshot.backendBaseUrl);
        url.searchParams.set('authUserId', String(snapshot.userId));
        url.searchParams.set('authUsername', window.localStorage.getItem('username') || '');
        const refresh = snapshot.refreshToken;
        if (token) url.searchParams.set('authToken', token);
        if (refresh) url.searchParams.set('authRefreshToken', refresh);
        await window.__TAURI__.core.invoke('open_bci_web_window', {path:url.pathname.slice(1)+url.search+url.hash});
        button.title = 'BCI Web';
      } catch (_) { button.title = '打开失败，请重试'; }
      finally { button.disabled = false; }
    };
    shadow.append(style, button); document.body.append(host);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install, {once:true});
  else install();
  let queued = false;
  new MutationObserver(() => {
    if (document.getElementById('bci-web-entry') || queued) return;
    queued = true; setTimeout(() => { queued = false; install(); }, 0);
  }).observe(document, {childList:true,subtree:true});
})();
