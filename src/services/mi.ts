import { invoke } from "@tauri-apps/api/core";

import type { EnsureMiModelParams, EnsureMiModelResult } from "./types";

export async function ensureMiModel({
  userId,
  baseUrl,
  authToken,
}: EnsureMiModelParams): Promise<EnsureMiModelResult> {
  return invoke<EnsureMiModelResult>("ensure_mi_model", {
    userId,
    backendBaseUrl: baseUrl,
    authToken: authToken ?? null,
  });
}

export async function retrainMiModel({
  userId,
  baseUrl,
  authToken,
}: EnsureMiModelParams): Promise<EnsureMiModelResult> {
  return invoke<EnsureMiModelResult>("retrain_mi_model", {
    userId,
    backendBaseUrl: baseUrl,
    authToken: authToken ?? null,
  });
}
