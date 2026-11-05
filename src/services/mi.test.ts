import { beforeEach, describe, expect, it, vi } from "vitest";

const invokeMock = vi.fn();

vi.mock("@tauri-apps/api/core", () => ({
  invoke: invokeMock,
}));

describe("mi service", () => {
  beforeEach(() => {
    invokeMock.mockReset();
  });

  it("invokes ensure_mi_model with the provided user id and backend context", async () => {
    invokeMock.mockResolvedValue({
      localModelDir: "/tmp/mi/model/11",
      source: "downloaded_model",
      modelRecord: { id: 11 },
      trainingRecord: { id: 10 },
    });

    const { ensureMiModel } = await import("./mi");
    const result = await ensureMiModel({
      userId: 1001,
      baseUrl: "https://mindsoul.cn",
      authToken: "jwt-token",
    });

    expect(invokeMock).toHaveBeenCalledWith("ensure_mi_model", {
      userId: 1001,
      backendBaseUrl: "https://mindsoul.cn",
      authToken: "jwt-token",
    });
    expect(result.localModelDir).toBe("/tmp/mi/model/11");
    expect(result.source).toBe("downloaded_model");
  });

  it("invokes retrain_mi_model to force a new model from the latest training record", async () => {
    invokeMock.mockResolvedValue({
      localModelDir: "/tmp/mi/model/12",
      source: "retrained_from_cached_bdf",
      modelRecord: { id: 12 },
      trainingRecord: { id: 10 },
    });

    const { retrainMiModel } = await import("./mi");
    const result = await retrainMiModel({
      userId: 1001,
      baseUrl: "https://mindsoul.cn",
      authToken: "jwt-token",
    });

    expect(invokeMock).toHaveBeenCalledWith("retrain_mi_model", {
      userId: 1001,
      backendBaseUrl: "https://mindsoul.cn",
      authToken: "jwt-token",
    });
    expect(result.localModelDir).toBe("/tmp/mi/model/12");
    expect(result.source).toBe("retrained_from_cached_bdf");
  });
});
