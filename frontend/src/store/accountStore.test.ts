// @vitest-environment jsdom

import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSessionResponse } from "../shared/types";

const api = vi.hoisted(() => ({
  getAccountSession: vi.fn(),
  loginAccount: vi.fn(),
  logoutAccount: vi.fn(),
}));

vi.mock("../shared/apiClient", () => ({
  ApiError: class ApiError extends Error {
    readonly status: number;
    readonly code: string;
    constructor(status: number, code: string, message?: string) {
      super(message || code);
      this.status = status;
      this.code = code;
    }
  },
  getAccountSession: api.getAccountSession,
  loginAccount: api.loginAccount,
  logoutAccount: api.logoutAccount,
}));

import { useAccountStore } from "./accountStore";

const AUTHENTICATED: AccountSessionResponse = {
  authenticated: true,
  account: {
    id: 1,
    username: "meeting-sema",
    display_name: "正式会议测试账号",
  },
  credential: {
    assigned: true,
    key_id: 1,
    label: "主来源",
    key_mask: "sk-****3456",
    provider: "qwen",
    model: "qwen3.8-livetranslate-flash-realtime",
    credential_version: "1:1",
  },
  session_expires_at: "2099-01-01T00:00:00Z",
};

function resetAccountStore() {
  useAccountStore.setState({
    phase: "idle",
    session: null,
    error: "",
    busy: false,
  });
}

describe("accountStore", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetAccountStore();
  });

  it("restores an authenticated session", async () => {
    api.getAccountSession.mockResolvedValue(AUTHENTICATED);
    await useAccountStore.getState().refreshAccount();
    const state = useAccountStore.getState();
    expect(state.phase).toBe("authenticated");
    expect(state.session?.account?.username).toBe("meeting-sema");
    expect(api.getAccountSession).toHaveBeenCalledWith(true);
  });

  it("shows the login screen for login_required without an error", async () => {
    api.getAccountSession.mockResolvedValue({
      authenticated: false,
      error: "login_required",
      needs_setup: true,
    });
    await useAccountStore.getState().refreshAccount();
    const state = useAccountStore.getState();
    expect(state.phase).toBe("unauthenticated");
    expect(state.error).toBe("");
  });

  it("marks an unavailable account service as a retryable error phase", async () => {
    api.getAccountSession.mockResolvedValue({
      authenticated: false,
      error: "account_service_unavailable",
      message: "账号服务不可达",
    });
    await useAccountStore.getState().refreshAccount();
    const state = useAccountStore.getState();
    expect(state.phase).toBe("error");
    expect(state.error).toBe("账号服务不可达");
  });

  it("logs in and exposes only the safe session response", async () => {
    api.loginAccount.mockResolvedValue(AUTHENTICATED);
    const ok = await useAccountStore
      .getState()
      .login("meeting-sema", "StrongPassword!42");
    expect(ok).toBe(true);
    expect(useAccountStore.getState().phase).toBe("authenticated");
    expect(api.loginAccount).toHaveBeenCalledWith(
      "meeting-sema",
      "StrongPassword!42",
    );
    expect(JSON.stringify(useAccountStore.getState().session)).not.toContain(
      "StrongPassword!42",
    );
  });

  it("maps an invalid credential error to a clear message", async () => {
    const { ApiError } = await import("../shared/apiClient");
    api.loginAccount.mockRejectedValue(
      new ApiError(401, "invalid_credentials", "账号或密码错误"),
    );
    const ok = await useAccountStore.getState().login("meeting-sema", "wrong");
    expect(ok).toBe(false);
    expect(useAccountStore.getState().error).toBe("账号或密码错误");
  });

  it("silently pulls the admin-selected key without leaving the current page", async () => {
    useAccountStore.setState({
      phase: "authenticated",
      session: AUTHENTICATED,
    });
    api.getAccountSession.mockResolvedValue({
      ...AUTHENTICATED,
      credential: {
        assigned: true,
        key_id: 2,
        label: "备用来源",
        key_mask: "LTAI****7890",
        provider: "aidge_bidirectional",
        model: "RealtimeSpeechTranslation",
        credential_version: "2:1",
      },
    });
    await useAccountStore.getState().syncAccount();
    const state = useAccountStore.getState();
    expect(state.phase).toBe("authenticated");
    expect(state.session?.credential?.label).toBe("备用来源");
    expect(state.session?.credential?.key_mask).toBe("LTAI****7890");
    expect(state.session?.credential?.provider).toBe("aidge_bidirectional");
    expect(api.getAccountSession).toHaveBeenCalledWith(true);
  });

  it("keeps the authenticated session during a transient sync failure", async () => {
    useAccountStore.setState({
      phase: "authenticated",
      session: AUTHENTICATED,
    });
    api.getAccountSession.mockRejectedValue(new Error("network down"));
    await useAccountStore.getState().syncAccount();
    const state = useAccountStore.getState();
    expect(state.phase).toBe("authenticated");
    expect(state.session?.credential?.label).toBe("主来源");
  });

  it("returns to unauthenticated after logout", async () => {
    useAccountStore.setState({
      phase: "authenticated",
      session: AUTHENTICATED,
    });
    api.logoutAccount.mockResolvedValue({
      ok: true,
      authenticated: false,
      needs_setup: true,
    });
    await useAccountStore.getState().logout();
    expect(useAccountStore.getState().phase).toBe("unauthenticated");
    expect(useAccountStore.getState().session).toBeNull();
  });
});
