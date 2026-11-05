import { describe, expect, it } from "vitest";

import { DEFAULT_BACKEND_BASE_URL } from "./config.js";

describe("bci-web config", () => {
  it("uses mindsoul backend by default", () => {
    expect(DEFAULT_BACKEND_BASE_URL).toBe("https://mindsoul.cn");
  });
});
