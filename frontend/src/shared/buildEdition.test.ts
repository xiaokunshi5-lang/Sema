import { describe, expect, it } from "vitest";
import {
  DEFAULT_BUILD_EDITION,
  normalizeBuildEdition,
} from "./buildEdition";

describe("build edition resolution", () => {
  it("defaults empty values to the account edition", () => {
    expect(DEFAULT_BUILD_EDITION).toBe("account");
    expect(normalizeBuildEdition(undefined)).toBe("account");
    expect(normalizeBuildEdition("")).toBe("account");
  });

  it("accepts only the two canonical edition identifiers", () => {
    expect(normalizeBuildEdition("account")).toBe("account");
    expect(normalizeBuildEdition("local_key")).toBe("local_key");
    expect(() => normalizeBuildEdition("local-key")).toThrow(
      'VITE_HARRY_EDITION must be "account" or "local_key"',
    );
    expect(() => normalizeBuildEdition("mixed")).toThrow(
      'VITE_HARRY_EDITION must be "account" or "local_key"',
    );
  });
});
