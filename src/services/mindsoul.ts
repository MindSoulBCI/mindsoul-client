import { invoke } from "@tauri-apps/api/core";

import appUrls from "../config/app-urls.json";
import { isTauriRuntime } from "./auth";
import type { AuthSession } from "./types";

export const MINDSOUL_WINDOW_LABEL = "mindsoul";
export const MINDSOUL_URL = appUrls.mindsoulDashboardUrl;

export function canOpenMindsoul(session: AuthSession | null): boolean {
  return Boolean(session?.token);
}

export async function openMindsoulWindow(
  session: AuthSession,
  url: string = dashboardForBackend(session.backendBaseUrl),
): Promise<void> {
  if (!isTauriRuntime()) {
    if (typeof window !== "undefined" && typeof window.open === "function") {
      window.open(url, "_blank", "noopener,noreferrer");
    }
    return;
  }
  await invoke("open_mindsoul_window", {
    url,
    authToken: session.token,
    refreshToken: session.refreshToken || null,
  });
}

export function dashboardForBackend(base?: string): string {
  if (!base) return MINDSOUL_URL;
  const u = new URL(base);
  if (['localhost', '127.0.0.1', '[::1]'].includes(u.hostname)) return 'http://127.0.0.1:3012/dashboard';
  return u.origin + '/dashboard';
}
export function sameBackend(a: string, b: string): boolean {
  const normalize = (value: string) => { const u = new URL(value); if (u.hostname === 'localhost') u.hostname = '127.0.0.1'; return u.origin; };
  try { return normalize(a) === normalize(b); } catch { return false; }
}
