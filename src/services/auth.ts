import { invoke } from "@tauri-apps/api/core";

import type {
  ApiResult,
  AuthSession,
  EmailRegisterParams,
  LoginParams,
  UsernameRegisterParams,
} from "./types";

const AUTH_STORAGE_KEY = "bci-auth-session";
const API_PREFIX = "/api";

export const DEFAULT_BACKEND_BASE_URL = "https://mindsoul.cn";

export const buildApiUrl = (baseUrl: string, path: string): string => {
  return `${baseUrl.replace(/\/+$/, "")}${API_PREFIX}${path}`;
};

export const buildLoginUrl = (baseUrl: string): string => {
  return buildApiUrl(baseUrl, "/user/auth/login");
};

/**
 * 浏览器（非 Tauri）请求 API 时使用：默认 mindsoul 后端改为同源相对路径 `/api/...`，
 * 由 Vite dev server / preview 代理到真实域名，避免服务端错误的 `Access-Control-Allow-Origin: http://localhost:*` 等 CORS 问题。
 * 自定义后端地址仍使用完整 URL。
 */
export const buildWebFetchApiUrl = (baseUrl: string, path: string): string => {
  const normalized = baseUrl.trim().replace(/\/+$/, "");
  if (normalized === "" || normalized === DEFAULT_BACKEND_BASE_URL) {
    return `${API_PREFIX}${path}`;
  }
  return buildApiUrl(baseUrl, path);
};

export const unwrapApiResult = <T>(result: ApiResult<T>): T => {
  if (result.code !== 200) {
    throw new Error(result.msg || "请求失败");
  }
  return result.data;
};

export const sendEmailCode = async (
  email: string,
  baseUrl: string = DEFAULT_BACKEND_BASE_URL,
): Promise<string> => {
  if (isTauriRuntime()) {
    return invoke<string>("send_email_code", {
      email,
      backendBaseUrl: baseUrl,
    });
  }

  const url = buildWebFetchApiUrl(baseUrl, "/user/auth/email/send-code");
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  const result = (await response.json()) as ApiResult<string>;
  return unwrapApiResult(result);
};

export const login = async ({
  username,
  password,
  baseUrl = DEFAULT_BACKEND_BASE_URL,
}: LoginParams): Promise<AuthSession> => {
  if (isTauriRuntime()) {
    return invoke<AuthSession>("login_doctor", {
      username,
      password,
      backendBaseUrl: baseUrl,
    });
  }

  const response = await fetch(buildWebFetchApiUrl(baseUrl, "/user/auth/login"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ username, password }),
  });
  const result = (await response.json()) as ApiResult<AuthSession>;
  return unwrapApiResult(result);
};

export const emailRegister = async ({
  email,
  verifyCode,
  username,
  password,
  institutionId = 1,
  baseUrl = DEFAULT_BACKEND_BASE_URL,
}: EmailRegisterParams): Promise<AuthSession> => {
  if (isTauriRuntime()) {
    return invoke<AuthSession>("email_register", {
      email,
      verifyCode,
      username,
      password,
      institutionId,
      backendBaseUrl: baseUrl,
    });
  }

  const url = buildWebFetchApiUrl(baseUrl, "/user/auth/email/register");
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, verifyCode, username, password, institutionId }),
  });
  const result = (await response.json()) as ApiResult<AuthSession>;
  return unwrapApiResult(result);
};

export const usernameRegister = async ({
  username,
  password,
  baseUrl = DEFAULT_BACKEND_BASE_URL,
}: UsernameRegisterParams): Promise<AuthSession> => {
  if (isTauriRuntime()) {
    return invoke<AuthSession>("username_register", {
      username,
      password,
      backendBaseUrl: baseUrl,
    });
  }

  const url = buildWebFetchApiUrl(baseUrl, "/user/auth/register");
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  const result = (await response.json()) as ApiResult<AuthSession>;
  return unwrapApiResult(result);
};

/**
 * 刷新 token
 */
export const refreshAuthToken = async (
  refreshToken: string,
  baseUrl: string = DEFAULT_BACKEND_BASE_URL,
): Promise<AuthSession> => {
  if (isTauriRuntime()) {
    return invoke<AuthSession>("refresh_token", {
      refreshToken,
      backendBaseUrl: baseUrl,
    });
  }

  const response = await fetch(buildWebFetchApiUrl(baseUrl, "/user/auth/refresh-token"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ token: refreshToken }),
  });
  const result = (await response.json()) as ApiResult<AuthSession>;
  return unwrapApiResult(result);
};

/**
 * 加载存储的会话
 */
export const loadAuthSession = (): AuthSession | null => {
  const raw = window.localStorage.getItem(AUTH_STORAGE_KEY);
  if (!raw) return null;

  try {
    return JSON.parse(raw) as AuthSession;
  } catch (_error) {
    window.localStorage.removeItem(AUTH_STORAGE_KEY);
    return null;
  }
};

/**
 * 保存会话（包含双 token）
 */
export const saveAuthSession = (session: AuthSession): void => {
  window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session));
};

/**
 * 清除会话
 */
export const clearAuthSession = (): void => {
  window.localStorage.removeItem(AUTH_STORAGE_KEY);
};

const COVER_LOGIN_PATH_KEY = "bci-cover-login-path";

export type CoverLoginPath = "institution" | "general";

export const saveCoverLoginPath = (path: CoverLoginPath): void => {
  window.localStorage.setItem(COVER_LOGIN_PATH_KEY, path);
};

export const loadCoverLoginPath = (): CoverLoginPath | null => {
  const raw = window.localStorage.getItem(COVER_LOGIN_PATH_KEY);
  if (raw === "institution" || raw === "general") return raw;
  return null;
};

/**
 * 校验并刷新 token，确保返回可用的 token
 * 1. 如果 token 有效，直接返回
 * 2. 如果 token 无效，尝试用 refreshToken 刷新
 * 3. 如果刷新失败，返回 null
 */
export const validateAndRefreshToken = async (
  baseUrl: string = DEFAULT_BACKEND_BASE_URL,
): Promise<AuthSession | null> => {
  const session = loadAuthSession();
  if (!session) {
    return null;
  }

  // 尝试用当前 token 请求一个需要认证的接口来验证有效性
  try {
    if (isTauriRuntime()) {
      // Tauri 环境通过 Rust 端验证
      await invoke<boolean>("validate_token", {
        token: session.token,
        backendBaseUrl: baseUrl,
      });
    } else {
      // 浏览器环境直接验证
      const response = await fetch(buildWebFetchApiUrl(baseUrl, "/user/current"), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.token}`,
        },
      });
      const result = (await response.json()) as ApiResult<unknown>;
      if (result.code === 401) {
        // token 无效，尝试刷新
        throw new Error("Token expired");
      }
    }
    // token 有效，返回当前 session
    return session;
  } catch {
    // token 无效或过期，尝试刷新
    try {
      const newSession = await refreshAuthToken(session.refreshToken, baseUrl);
      saveAuthSession(newSession);
      return newSession;
    } catch {
      // 刷新失败，清除会话
      clearAuthSession();
      return null;
    }
  }
};

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}
