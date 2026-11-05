import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthSession } from "./types";

const invokeMock = vi.fn();

const { isTauriRuntimeMock } = vi.hoisted(() => {
  const isTauriRuntimeMock = vi.fn(() => true);
  return { isTauriRuntimeMock };
});

vi.mock("@tauri-apps/api/core", () => ({
  invoke: invokeMock,
}));

vi.mock("./auth", () => ({
  isTauriRuntime: () => isTauriRuntimeMock(),
}));

const session: AuthSession = {
  id: 7,
  username: "doctor_a",
  token: "jwt-token",
  refreshToken: "refresh-token",
};

describe("mindsoul service", () => {
  beforeEach(() => {
    invokeMock.mockReset();
    isTauriRuntimeMock.mockReturnValue(true);
  });

  it("uses a stable remote url and window label", async () => {
    const { MINDSOUL_URL, MINDSOUL_WINDOW_LABEL } = await import("./mindsoul");

    expect(MINDSOUL_URL).toBe("https://mindsoul.cn/dashboard");
    expect(MINDSOUL_WINDOW_LABEL).toBe("mindsoul");
  });

  it("only allows opening mindsoul after login session exists", async () => {
    const { canOpenMindsoul } = await import("./mindsoul");

    expect(canOpenMindsoul(null)).toBe(false);
    expect(canOpenMindsoul(session)).toBe(true);
  });

  it("opens mindsoul in tauri and injects the current auth token", async () => {
    invokeMock.mockResolvedValue(undefined);

    const { openMindsoulWindow } = await import("./mindsoul");
    await openMindsoulWindow(session);

    expect(invokeMock).toHaveBeenCalledWith("open_mindsoul_window", {
      url: "https://mindsoul.cn/dashboard",
      authToken: "jwt-token",
      refreshToken: "refresh-token",
    });
  });

  it("opens remote dashboard in a new tab when not in Tauri", async () => {
    isTauriRuntimeMock.mockReturnValue(false);
    const openSpy = vi.fn();
    vi.stubGlobal("window", { open: openSpy });

    const { openMindsoulWindow, MINDSOUL_URL } = await import("./mindsoul");
    await openMindsoulWindow(session);

    expect(invokeMock).not.toHaveBeenCalled();
    expect(openSpy).toHaveBeenCalledWith(
      MINDSOUL_URL,
      "_blank",
      "noopener,noreferrer",
    );

    vi.unstubAllGlobals();
  });
});
