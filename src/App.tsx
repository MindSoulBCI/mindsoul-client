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
import { openMindsoulWindow } from './services/mindsoul';
import type { AuthSession } from './services/types';
import './App.css';

export function getInitialLaunchingState(session: AuthSession | null): boolean {
  return Boolean(session);
}

function App() {
  const [authSession, setAuthSession] = useState<AuthSession | null>(() =>
    loadAuthSession(),
  );
  const [backendBaseUrl, setBackendBaseUrl] = useState(DEFAULT_BACKEND_BASE_URL);
  const [menuError, setMenuError] = useState('');
  const [isLaunching, setIsLaunching] = useState(() =>
    getInitialLaunchingState(loadAuthSession()),
  );

  // 启动时调用 ensure_auth_token 验证/刷新 token
  useEffect(() => {
    const session = loadAuthSession();
    if (!session) return;

    setIsLaunching(true);
    void invoke<AuthSession>('ensure_auth_token', {
      token: session.token,
      refreshToken: session.refreshToken || null,
      backendBaseUrl,
    })
      .then((newSession) => {
        saveAuthSession(newSession);
        setAuthSession(newSession);
        setIsLaunching(false);
      })
      .catch(() => {
        clearAuthSession();
        setAuthSession(null);
        setIsLaunching(false);
      });
  }, []);

  // token 验证通过后打开 MindSoul
  useEffect(() => {
    if (!authSession || isLaunching) return;
    setIsLaunching(true);
    setMenuError('');
    void openMindsoulWindow(authSession).catch((error) => {
      console.error('打开 MindSoul 失败:', error);
      setIsLaunching(false);
      setMenuError(getErrorMessage(error));
    });
  }, [authSession, isLaunching]);

  // 已登录时显示轻量 loading 页（MindSoul 窗口打开后主窗口会被 Rust 端 hide）
  if (authSession) {
    return (
      <div className="splash-loading">
        <img src={mindsoulLogoUrl} alt="MindSoul" className="splash-logo" />
        <p className="splash-text">
          {menuError ? `打开失败：${menuError}` : '正在打开 MindSoul 控制台...'}
        </p>
        {menuError && (
          <button
            style={{ marginTop: 12, padding: '8px 24px', border: '1px solid #e5e7eb', borderRadius: 6, background: '#fff', cursor: 'pointer', color: '#6b7280' }}
            onClick={() => {
              clearAuthSession();
              setAuthSession(null);
              setIsLaunching(false);
              setMenuError('');
            }}
          >
            返回登录
          </button>
        )}
      </div>
    );
  }

  return (
    <CoverLogin
      baseUrl={backendBaseUrl}
      onBaseUrlChange={setBackendBaseUrl}
      onLoggedIn={(session) => {
        saveAuthSession(session);
        setAuthSession(session);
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
