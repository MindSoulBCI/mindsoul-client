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
  url: string = MINDSOUL_URL,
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
