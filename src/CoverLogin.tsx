import { useEffect, useState } from 'react';

import mindsoulLogoUrl from './assets/mindsoul-logo.png';
import {
  DEFAULT_BACKEND_BASE_URL,
  emailRegister,
  login,
  saveCoverLoginPath,
  sendEmailCode,
  usernameRegister,
} from './services/auth';
import type { AuthSession } from './services/types';

export type CoverLoginProps = {
  readonly baseUrl: string;
  readonly onBaseUrlChange: (url: string) => void;
  readonly onLoggedIn: (session: AuthSession) => void;
};

type CoverStep =
  | 'role'
  | 'auth-mode'
  | 'email-login'
  | 'email-register-verify'
  | 'email-register-password'
  | 'username-register'
  | 'forgot-password-verify'
  | 'forgot-password-reset';

type UserRole = 'institution' | 'general';

const CODE_COOLDOWN_SEC = 60;

function CoverLogo({ size = 'md' }: { readonly size?: 'md' | 'sm' }) {
  return (
    <img
      src={mindsoulLogoUrl}
      alt="MindSoul"
      className={size === 'sm' ? 'cover-logo-img cover-logo-img--sm' : 'cover-logo-img'}
    />
  );
}

function isValidEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
}

export default function CoverLogin({
  baseUrl,
  onBaseUrlChange,
  onLoggedIn,
}: CoverLoginProps) {
  const [step, setStep] = useState<CoverStep>('role');
  const [userRole, setUserRole] = useState<UserRole>('institution');

  // shared fields
  const [email, setEmail] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [passwordConfirm, setPasswordConfirm] = useState('');
  const [verificationCode, setVerificationCode] = useState('');
  const [agreed, setAgreed] = useState(false);

  // UI state
  const [codeCooldown, setCodeCooldown] = useState(0);
  const [codeSentOnce, setCodeSentOnce] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (codeCooldown <= 0) return;
    const id = window.setInterval(() => {
      setCodeCooldown((s) => (s <= 1 ? 0 : s - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [codeCooldown]);

  const resolvedBaseUrl = baseUrl.trim() || DEFAULT_BACKEND_BASE_URL;

  const resetForm = () => {
    setEmail('');
    setUsername('');
    setPassword('');
    setPasswordConfirm('');
    setVerificationCode('');
    setCodeSentOnce(false);
    setCodeCooldown(0);
    setError('');
    setIsSubmitting(false);
  };

  const goTo = (next: CoverStep) => {
    setError('');
    setStep(next);
  };

  const goToAuthMode = () => {
    resetForm();
    goTo('auth-mode');
  };

  // ---- Send email code ----
  const sendOrResendCode = () => {
    if (codeCooldown > 0) return;
    setError('');
    setCodeSentOnce(true);
    setCodeCooldown(CODE_COOLDOWN_SEC);
    sendEmailCode(email.trim(), resolvedBaseUrl).catch((err) => {
      setError(getErrorMessage(err));
      setCodeCooldown(0);
    });
  };

  // ---- Handlers ----
  const handleLoginSuccess = (session: AuthSession) => {
    saveCoverLoginPath(userRole);
    onLoggedIn(session);
  };

  const handleEmailLogin = () => {
    setError('');
    setIsSubmitting(true);
    login({ username: email.trim(), password, baseUrl: resolvedBaseUrl })
      .then(handleLoginSuccess)
      .catch((err) => setError(getErrorMessage(err)))
      .finally(() => setIsSubmitting(false));
  };

  const handleEmailRegister = () => {
    setError('');
    setIsSubmitting(true);
    const emailVal = email.trim();
    emailRegister({
      email: emailVal,
      verifyCode: verificationCode.trim(),
      username: emailVal.split('@')[0],
      password,
      baseUrl: resolvedBaseUrl,
    })
      .then(handleLoginSuccess)
      .catch((err) => setError(getErrorMessage(err)))
      .finally(() => setIsSubmitting(false));
  };

  const handleUsernameRegister = () => {
    setError('');
    setIsSubmitting(true);
    usernameRegister({
      username: username.trim(),
      password,
      baseUrl: resolvedBaseUrl,
    })
      .then(handleLoginSuccess)
      .catch((err) => setError(getErrorMessage(err)))
      .finally(() => setIsSubmitting(false));
  };

  const handleForgotPasswordReset = () => {
    setError('');
    setIsSubmitting(true);
    const emailVal = email.trim();
    emailRegister({
      email: emailVal,
      verifyCode: verificationCode.trim(),
      username: emailVal.split('@')[0],
      password,
      baseUrl: resolvedBaseUrl,
    })
      .then(handleLoginSuccess)
      .catch((err) => setError(getErrorMessage(err)))
      .finally(() => setIsSubmitting(false));
  };

  // ---- Computed ----
  const canSendCode = !codeCooldown && isValidEmail(email);
  const canGoEmailRegisterPassword =
    agreed && isValidEmail(email) && codeSentOnce && verificationCode.trim().length >= 4;
  const canSubmitEmailLogin =
    !isSubmitting && isValidEmail(email) && password.length > 0;
  const canSubmitEmailRegister =
    !isSubmitting && password.length > 0 && password === passwordConfirm;
  const canSubmitUsernameRegister =
    !isSubmitting &&
    agreed &&
    username.trim().length >= 2 &&
    password.length > 0 &&
    password === passwordConfirm;
  const canGoForgotReset =
    isValidEmail(email) && codeSentOnce && verificationCode.trim().length >= 4;
  const canSubmitForgotReset =
    !isSubmitting && password.length > 0 && password === passwordConfirm;

  const topRoleLabel =
    userRole === 'institution' ? '医院机构' : '普通用户';

  // ---- Advanced settings block (reused) ----
  const advancedSettings = (className = 'cover-advanced') => (
    <details className={className}>
      <summary>高级设置 · 后端地址</summary>
      <label className="cover-advanced-field">
        <span>后端地址</span>
        <input
          value={baseUrl}
          onChange={(e) => onBaseUrlChange(e.target.value)}
          placeholder={DEFAULT_BACKEND_BASE_URL}
        />
      </label>
    </details>
  );

  const errorBlock = (className = 'cover-error') =>
    error ? <p className={className}>{error}</p> : null;

  // ============================ RENDER ============================

  return (
    <div className={`cover-page cover-page--wireframe cover-page--${step}`}>
      <p style={{position:'absolute',top:12,left:20,fontSize:12,color:'#64748b'}}>
        {resolvedBaseUrl.includes('127.0.0.1') || resolvedBaseUrl.includes('localhost') ? '本地环境' : '服务地址'} · {resolvedBaseUrl}
      </p>
      {/* ---- Step: Role ---- */}
      {step === 'role' && (
        <>
          <div className="cover-role-header">
            <CoverLogo size="sm" />
            <p className="cover-tagline cover-tagline--corner">
              跨越终端，塑造未来-BCI的安卓系统
            </p>
          </div>

          <div className="cover-role-main">
            <h1 className="cover-role-title">选择角色类型</h1>
            <div className="cover-role-cards">
              <button
                type="button"
                className="cover-role-card"
                onClick={() => {
                  setUserRole('institution');
                  goTo('auth-mode');
                }}
              >
                <span className="cover-role-card-label">科研/医院机构</span>
              </button>
              <button
                type="button"
                className="cover-role-card"
                onClick={() => {
                  setUserRole('general');
                  goTo('auth-mode');
                }}
              >
                <span className="cover-role-card-label">普通用户</span>
              </button>
            </div>
          </div>

          {advancedSettings()}
          {errorBlock()}
        </>
      )}

      {/* ---- Step: Auth Mode ---- */}
      {step === 'auth-mode' && (
        <>
          <header className="cover-top-label">{topRoleLabel}</header>
          <div className="cover-card cover-card--wireframe">
            <div className="cover-brand">
              <CoverLogo />
              <p className="cover-tagline">
                跨越终端，塑造未来—BCI的安卓系统
              </p>
            </div>

            <div className="cover-form">
              <h2 className="cover-step-title">选择登录方式</h2>
              <button
                type="button"
                className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                onClick={() => { resetForm(); goTo('email-login'); }}
              >
                邮箱登录
              </button>
              <button
                type="button"
                className="cover-wire-btn cover-next-btn"
                onClick={() => { resetForm(); goTo('email-register-verify'); }}
              >
                邮箱注册
              </button>
              <button
                type="button"
                className="cover-wire-btn cover-next-btn"
                onClick={() => { resetForm(); goTo('username-register'); }}
              >
                用户名注册
              </button>
            </div>

            <button
              type="button"
              className="cover-back-link"
              onClick={() => goTo('role')}
            >
              返回选择角色
            </button>

            {advancedSettings()}
            {errorBlock()}
          </div>
        </>
      )}

      {/* ---- Step: Email Login ---- */}
      {step === 'email-login' && (
        <>
          <header className="cover-top-label">{topRoleLabel}</header>
          <div className="cover-card cover-card--wireframe">
            <div className="cover-brand">
              <CoverLogo />
              <p className="cover-tagline">
                跨越终端，塑造未来—BCI的安卓系统
              </p>
            </div>

            <div className="cover-form">
              <h2 className="cover-step-title">邮箱登录</h2>
              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="email"
                    autoComplete="username"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="请输入邮箱"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="请输入密码"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <button
                type="button"
                className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                disabled={!canSubmitEmailLogin}
                onClick={handleEmailLogin}
              >
                {isSubmitting ? '登录中...' : '登录'}
              </button>

              <button
                type="button"
                className="cover-back-link"
                onClick={() => {
                  resetForm();
                  goTo('forgot-password-verify');
                }}
              >
                忘记密码？
              </button>
            </div>

            <button
              type="button"
              className="cover-back-link"
              onClick={goToAuthMode}
            >
              返回选择登录方式
            </button>

            {advancedSettings()}
            {errorBlock()}
          </div>
        </>
      )}

      {/* ---- Step: Email Register — Verify ---- */}
      {step === 'email-register-verify' && (
        <>
          <header className="cover-top-label">{topRoleLabel}</header>
          <div className="cover-card cover-card--wireframe">
            <div className="cover-brand">
              <CoverLogo />
              <p className="cover-tagline">
                跨越终端，塑造未来—BCI的安卓系统
              </p>
            </div>

            <div className="cover-form">
              <h2 className="cover-step-title">邮箱注册</h2>
              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="email"
                    autoComplete="username"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="请输入邮箱账户"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <div className="cover-field cover-code-row">
                <div className="cover-code-row-inner">
                  <div className="cover-input-wrap cover-input-wrap--code">
                    <input
                      aria-label="验证码"
                      type="text"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      value={verificationCode}
                      onChange={(e) => setVerificationCode(e.target.value)}
                      placeholder="请输入验证码"
                    />
                  </div>
                  <span className="cover-code-timer" aria-live="polite">
                    {codeCooldown > 0 ? `${codeCooldown}S` : ''}
                  </span>
                  <div className="cover-code-actions cover-code-actions--inline">
                    <button
                      type="button"
                      className="cover-wire-btn"
                      disabled={!canSendCode}
                      onClick={sendOrResendCode}
                    >
                      {codeSentOnce ? '重新发送' : '发送验证码'}
                    </button>
                  </div>
                </div>
              </div>

              <label className="cover-agree">
                <input
                  type="checkbox"
                  checked={agreed}
                  onChange={(e) => setAgreed(e.target.checked)}
                />
                <span>注册同意《用户与隐私协议》</span>
              </label>

              <button
                type="button"
                className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                disabled={!canGoEmailRegisterPassword}
                onClick={() => goTo('email-register-password')}
              >
                下一步
              </button>
            </div>

            <button
              type="button"
              className="cover-back-link"
              onClick={goToAuthMode}
            >
              返回选择登录方式
            </button>

            {advancedSettings()}
            {errorBlock()}
          </div>
        </>
      )}

      {/* ---- Step: Email Register — Password ---- */}
      {step === 'email-register-password' && (
        <>
          <div className="cover-password-shell">
            <div className="cover-brand-corner">
              <CoverLogo size="sm" />
              <p className="cover-tagline cover-tagline--corner">
                跨越终端，塑造未来—非植入式BCI与AI模型训练平台
              </p>
            </div>

            <div className="cover-password-center">
              <h2 className="cover-step-title">设置密码</h2>

              <div className="cover-form cover-form--narrow">
                <label className="cover-field">
                  <div className="cover-input-wrap">
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="设置密码"
                    />
                    <span className="cover-input-accent" aria-hidden>⚡</span>
                  </div>
                </label>

                <label className="cover-field">
                  <div className="cover-input-wrap">
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={passwordConfirm}
                      onChange={(e) => setPasswordConfirm(e.target.value)}
                      placeholder="确认密码"
                    />
                    <span className="cover-input-accent" aria-hidden>⚡</span>
                  </div>
                </label>

                <button
                  type="button"
                  className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                  disabled={!canSubmitEmailRegister}
                  onClick={handleEmailRegister}
                >
                  {isSubmitting ? '注册中...' : '注册'}
                </button>
              </div>

              <button
                type="button"
                className="cover-back-link"
                disabled={isSubmitting}
                onClick={() => goTo('email-register-verify')}
              >
                返回上一步
              </button>
            </div>
          </div>

          {advancedSettings('cover-advanced cover-advanced--footer')}
          {errorBlock('cover-error cover-error--footer')}
        </>
      )}

      {/* ---- Step: Username Register ---- */}
      {step === 'username-register' && (
        <>
          <header className="cover-top-label">{topRoleLabel}</header>
          <div className="cover-card cover-card--wireframe">
            <div className="cover-brand">
              <CoverLogo />
              <p className="cover-tagline">
                跨越终端，塑造未来—BCI的安卓系统
              </p>
            </div>

            <div className="cover-form">
              <h2 className="cover-step-title">用户名注册</h2>

              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="text"
                    autoComplete="username"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="请输入用户名"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="设置密码"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={passwordConfirm}
                    onChange={(e) => setPasswordConfirm(e.target.value)}
                    placeholder="确认密码"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <label className="cover-agree">
                <input
                  type="checkbox"
                  checked={agreed}
                  onChange={(e) => setAgreed(e.target.checked)}
                />
                <span>注册同意《用户与隐私协议》</span>
              </label>

              <button
                type="button"
                className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                disabled={!canSubmitUsernameRegister}
                onClick={handleUsernameRegister}
              >
                {isSubmitting ? '注册中...' : '注册'}
              </button>
            </div>

            <button
              type="button"
              className="cover-back-link"
              onClick={goToAuthMode}
            >
              返回选择登录方式
            </button>

            {advancedSettings()}
            {errorBlock()}
          </div>
        </>
      )}

      {/* ---- Step: Forgot Password — Verify ---- */}
      {step === 'forgot-password-verify' && (
        <>
          <header className="cover-top-label">{topRoleLabel}</header>
          <div className="cover-card cover-card--wireframe">
            <div className="cover-brand">
              <CoverLogo />
              <p className="cover-tagline">
                跨越终端，塑造未来—BCI的安卓系统
              </p>
            </div>

            <div className="cover-form">
              <h2 className="cover-step-title">忘记密码</h2>

              <label className="cover-field">
                <div className="cover-input-wrap">
                  <input
                    type="email"
                    autoComplete="username"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="请输入注册邮箱"
                  />
                  <span className="cover-input-accent" aria-hidden>⚡</span>
                </div>
              </label>

              <div className="cover-field cover-code-row">
                <div className="cover-code-row-inner">
                  <div className="cover-input-wrap cover-input-wrap--code">
                    <input
                      aria-label="验证码"
                      type="text"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      value={verificationCode}
                      onChange={(e) => setVerificationCode(e.target.value)}
                      placeholder="请输入验证码"
                    />
                  </div>
                  <span className="cover-code-timer" aria-live="polite">
                    {codeCooldown > 0 ? `${codeCooldown}S` : ''}
                  </span>
                  <div className="cover-code-actions cover-code-actions--inline">
                    <button
                      type="button"
                      className="cover-wire-btn"
                      disabled={!canSendCode}
                      onClick={sendOrResendCode}
                    >
                      {codeSentOnce ? '重新发送' : '发送验证码'}
                    </button>
                  </div>
                </div>
              </div>

              <button
                type="button"
                className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                disabled={!canGoForgotReset}
                onClick={() => goTo('forgot-password-reset')}
              >
                下一步
              </button>
            </div>

            <button
              type="button"
              className="cover-back-link"
              onClick={() => { resetForm(); goTo('email-login'); }}
            >
              返回登录
            </button>

            {advancedSettings()}
            {errorBlock()}
          </div>
        </>
      )}

      {/* ---- Step: Forgot Password — Reset ---- */}
      {step === 'forgot-password-reset' && (
        <>
          <div className="cover-password-shell">
            <div className="cover-brand-corner">
              <CoverLogo size="sm" />
              <p className="cover-tagline cover-tagline--corner">
                跨越终端，塑造未来—非植入式BCI与AI模型训练平台
              </p>
            </div>

            <div className="cover-password-center">
              <h2 className="cover-step-title">重置密码</h2>

              <div className="cover-form cover-form--narrow">
                <label className="cover-field">
                  <div className="cover-input-wrap">
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="设置新密码"
                    />
                    <span className="cover-input-accent" aria-hidden>⚡</span>
                  </div>
                </label>

                <label className="cover-field">
                  <div className="cover-input-wrap">
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={passwordConfirm}
                      onChange={(e) => setPasswordConfirm(e.target.value)}
                      placeholder="确认新密码"
                    />
                    <span className="cover-input-accent" aria-hidden>⚡</span>
                  </div>
                </label>

                <button
                  type="button"
                  className="cover-wire-btn cover-wire-btn--primary cover-next-btn"
                  disabled={!canSubmitForgotReset}
                  onClick={handleForgotPasswordReset}
                >
                  {isSubmitting ? '重置中...' : '重置密码并登录'}
                </button>
              </div>

              <button
                type="button"
                className="cover-back-link"
                disabled={isSubmitting}
                onClick={() => goTo('forgot-password-verify')}
              >
                返回上一步
              </button>
            </div>
          </div>

          {advancedSettings('cover-advanced cover-advanced--footer')}
          {errorBlock('cover-error cover-error--footer')}
        </>
      )}
    </div>
  );
}

function getErrorMessage(error: unknown): string {
  if (typeof error === 'string') return error;
  if (error instanceof Error) return error.message;
  return '操作失败，请重试';
}
