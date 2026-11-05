import { describe, expect, it } from "vitest";

import {
  buildLoginUrl,
  buildWebFetchApiUrl,
  DEFAULT_BACKEND_BASE_URL,
  unwrapApiResult,
} from "./auth";

describe("unwrapApiResult", () => {
  it("returns data when code is 200", () => {
    expect(
      unwrapApiResult({
        code: 200,
        msg: "操作成功",
        data: {
          id: 7,
          username: "desktop_user",
          token: "jwt-token",
        },
      }),
    ).toEqual({
      id: 7,
      username: "desktop_user",
      token: "jwt-token",
    });
  });
});

describe("buildLoginUrl", () => {
  it("uses the documented auth login endpoint for the default backend", () => {
    expect(buildLoginUrl(DEFAULT_BACKEND_BASE_URL)).toBe(
      "https://mindsoul.cn/api/user/auth/login",
    );
  });

  it("normalizes trailing slashes before appending the auth login endpoint", () => {
    expect(buildLoginUrl("https://mindsoul.cn/")).toBe(
      "https://mindsoul.cn/api/user/auth/login",
    );
  });
});

describe("buildWebFetchApiUrl", () => {
  it("uses same-origin relative paths for the default backend so Vite proxy applies", () => {
    expect(
      buildWebFetchApiUrl(DEFAULT_BACKEND_BASE_URL, "/user/auth/login"),
    ).toBe("/api/user/auth/login");
  });

  it("uses full URL when a custom backend is configured", () => {
    expect(
      buildWebFetchApiUrl("https://example.com/", "/user/auth/login"),
    ).toBe("https://example.com/api/user/auth/login");
  });
});
