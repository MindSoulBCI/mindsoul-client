// Refresh identity without erasing the same user's profile on token rotation.
(() => {
  if (window.__mindsoulAuthLifecycle) return;
  window.__mindsoulAuthLifecycle = true;
  const remove = Storage.prototype.removeItem;
  const keys = ['authToken','refreshToken','userId','username','userEmail','userRole','backendRole','orgId','orgName','institutionId','loginMethod'];
  const wipe = () => keys.forEach(k => remove.call(localStorage,k));
  let loggedOut = false;
  Storage.prototype.removeItem = function(key) {
    remove.call(this,key);
    if (this === localStorage && key === 'authToken' && !loggedOut) {
      loggedOut = true;
      sessionStorage.setItem('mindsoul-logout-epoch', String(window.__mindsoulSessionEpoch ?? 'pending'));
      wipe();
      void window.__TAURI__?.core?.invoke('logout_from_mindsoul');
    }
  };
  async function restore() {
    const startedEpoch = window.__mindsoulSessionEpoch;
    try {
      const current = await window.__TAURI__.core.invoke('desktop_web_session');
      if (startedEpoch !== window.__mindsoulSessionEpoch) return;
      const blocked = sessionStorage.getItem('mindsoul-logout-epoch');
      if (loggedOut || blocked === String(current.epoch) || blocked === 'pending') {
        if (blocked === 'pending') sessionStorage.setItem('mindsoul-logout-epoch',String(current.epoch));
        return;
      }
      if (!current.token || !current.userId) {wipe();return;}
      const changed = window.__mindsoulApplySession(current);
      // A full document reload lets the website read the restored identity anew.
      if (changed) window.location.reload();
    } catch (error) {
      console.warn('[Mindsoul] 网页账户同步失败，请重新登录客户端。');
    }
  }
  if (window.__TAURI__?.core) void restore();
  else document.addEventListener('DOMContentLoaded', () => {if(window.__TAURI__?.core) void restore();}, {once:true});
})();
