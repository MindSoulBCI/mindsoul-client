// Apply verified native identity BEFORE the website reads its initial user state.
(() => {
  if (window.__mindsoulApplySession) return;
  const profileKeys = ['username','userEmail','userRole','backendRole','orgId','orgName','institutionId','loginMethod'];
  const remove = Storage.prototype.removeItem;
  window.__mindsoulApplySession = current => {
    if (!current?.token || !current.userId) throw new Error('缺少有效登录账户');
    const profile = current.profile || {};
    if (String(profile.id) !== String(current.userId)) throw new Error('账户资料不一致');
    const oldId = localStorage.getItem('userId');
    const changedAccount = oldId !== String(current.userId);
    let changed = false;
    const put = (key,value) => {
      if (value === undefined || value === null || value === '') return;
      const text = String(value);
      if (localStorage.getItem(key) !== text) { localStorage.setItem(key,text); changed=true; }
    };
    if (changedAccount) {
      profileKeys.forEach(key => remove.call(localStorage,key));
      remove.call(localStorage,'refreshToken');
      changed=true;
    }
    put('authToken',current.token); put('userId',current.userId);
    if (current.refreshToken) put('refreshToken',current.refreshToken);
    else remove.call(localStorage,'refreshToken');
    put('username',profile.username);
    put('userEmail',profile.email ?? profile.user_email);
    const role = profile.user_type ?? profile.userType ?? profile.role;
    if (['ADMIN','DOCTOR','CUSTOMER'].includes(role)) {
      put('backendRole',role);
      put('userRole',role === 'DOCTOR' ? 'org_admin' : 'member');
    }
    const institution = Object.prototype.hasOwnProperty.call(profile, 'institution_id') ? profile.institution_id : profile.institutionId;
    if (institution !== undefined) {
      if (institution === null || institution === '') {
        for (const key of ['institutionId','orgId','orgName']) {
          if (localStorage.getItem(key) !== null) {remove.call(localStorage,key);changed=true;}
        }
      } else {
        put('institutionId',institution);put('orgId',institution);
        put('orgName',profile.institution_name ?? profile.institutionName ?? profile.orgName);
      }
    }
    put('loginMethod',profile.login_method ?? profile.loginMethod);
    window.__mindsoulSessionEpoch=current.epoch;
    window.__mindsoulBackendBaseUrl=current.backendBaseUrl;
    return changed;
  };
})();
