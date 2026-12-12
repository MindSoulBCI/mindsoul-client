import { useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';

import CoverLogin from './CoverLogin';
import mindsoulLogoUrl from './assets/mindsoul-logo.png';
import {
  clearAuthSession,
  DEFAULT_BACKEND_BASE_URL,
  loadAuthSession,
  saveAuthSession,
} from './services/auth';
import { openMindsoulWindow, sameBackend } from './services/mindsoul';
import type { AuthSession } from './services/types';
import './App.css';

export function getInitialLaunchingState(session: AuthSession | null): boolean {
  return Boolean(session);
}

function App() {
  const [authSession, setAuthSession] = useState<AuthSession | null>(null);
  const [backendBaseUrl, setBackendBaseUrl] = useState(DEFAULT_BACKEND_BASE_URL);
  const [menuError, setMenuError] = useState('');
  const [isLaunching, setIsLaunching] = useState(true);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const session = loadAuthSession();
      const base = DEFAULT_BACKEND_BASE_URL;
      if (cancelled) return;
      setBackendBaseUrl(base);
      localStorage.setItem('bci-selected-backend', base);
      if (!session || !sameBackend(session.backendBaseUrl || DEFAULT_BACKEND_BASE_URL, base)) {
        clearAuthSession(); setIsLaunching(false); return;
      }
      const verified = await invoke<AuthSession>('ensure_auth_token', {
        token: session.token, refreshToken: session.refreshToken || null, backendBaseUrl: base,
      });
      if (cancelled) return;
      const restored = {...verified, backendBaseUrl: base};
      saveAuthSession(restored); setAuthSession(restored); setIsLaunching(false);
    })().catch(() => { if (!cancelled) { clearAuthSession(); setAuthSession(null); setIsLaunching(false); } });
    return () => { cancelled = true; };
  }, []);

  // token 验证通过后打开 MindSoul
  useEffect(() => {
    if (!authSession || isLaunching || menuError) return;
    setIsLaunching(true);
    setMenuError('');
    void openMindsoulWindow(authSession).catch((error) => {
      console.error('打开 MindSoul 失败:', error);
      setIsLaunching(false);
      setMenuError(getErrorMessage(error));
    });
  }, [authSession, isLaunching, menuError]);

  // 已登录时显示轻量 loading 页（MindSoul 窗口打开后主窗口会被 Rust 端 hide）
  if (authSession) {
    return (
      <div className="splash-loading">
        <img src={mindsoulLogoUrl} alt="MindSoul" className="splash-logo" />
        <p className="splash-text">
          {menuError ? `打开失败：${menuError}` : '正在打开 Mindsoul 在线工作台...'}
        </p>
        {(
          <button
            style={{ marginTop: 12, padding: '8px 24px', border: '1px solid #e5e7eb', borderRadius: 6, background: '#fff', cursor: 'pointer', color: '#6b7280' }}
            onClick={() => {
              void invoke('logout_from_mindsoul');
              clearAuthSession();
              setAuthSession(null);
              setIsLaunching(false);
              setMenuError('');
            }}
          >
            切换账户
          </button>
        )}
      </div>
    );
  }

  if (isLaunching) return <div className="splash-loading">正在检查登录环境…</div>;

  return (
    <CoverLogin
      baseUrl={backendBaseUrl}
      onBaseUrlChange={(base) => { setBackendBaseUrl(base); localStorage.setItem('bci-selected-backend', base); }}
      onLoggedIn={(session) => {
        const scoped = {...session, backendBaseUrl};
        saveAuthSession(scoped);
        setAuthSession(scoped);
      }}
    />
  );
}

function getErrorMessage(error: unknown): string {
  if (typeof error === 'string') {
    return error;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return '操作失败，请重试';
}

export default App;
