import { describe, expect, it } from "vitest";
import { formatTranslationError } from "./translationError";

const identity = (message: string, ...args: Array<string | number>) =>
  message.replace(/\{(\d+)\}/g, (_match, index: string) => String(args[Number(index)]));

describe("formatTranslationError", () => {
  it("explains the exhausted free-only quota and retains the provider code", () => {
    const result = formatTranslationError(
      {
        type: "engine_error",
        code: "translation_failed",
        message: "dashscope_http_403:AllocationQuota.FreeTierOnly",
      },
      identity,
    );

    expect(result).toContain("仅分配了免费额度");
    expect(result).toContain("AllocationQuota.FreeTierOnly");
  });

  it("shows the HTTP status without exposing arbitrary provider response text", () => {
    const result = formatTranslationError(
      {
        type: "engine_error",
        code: "translation_failed",
        message: "dashscope_http_429:private provider text",
      },
      identity,
    );

    expect(result).toContain("HTTP 429");
    expect(result).not.toContain("private provider text");
  });
});
