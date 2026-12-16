import { create } from "zustand";
import {
  ApiError,
  getAccountSession,
  loginAccount,
  logoutAccount,
} from "../shared/apiClient";
import type { AccountSessionResponse } from "../shared/types";

export type AccountPhase =
  | "idle"
  | "checking"
  | "authenticated"
  | "unauthenticated"
  | "error";

interface AccountState {
  phase: AccountPhase;
  session: AccountSessionResponse | null;
  error: string;
  busy: boolean;
  refreshAccount: () => Promise<void>;
  syncAccount: () => Promise<void>;
  login: (username: string, password: string) => Promise<boolean>;
  logout: () => Promise<void>;
}

const ERROR_MESSAGES: Record<string, string> = {
  invalid_credentials: "账号或密码错误，请重新输入。",
  rate_limited: "尝试次数过多，请稍等几分钟后再试。",
  account_disabled: "这个测试账号已停用，请联系管理员。",
  no_assigned_key: "测试账号尚未分配翻译密钥，请联系管理员。",
  key_disabled: "测试账号绑定的翻译密钥已停用，请联系管理员。",
  session_expired: "登录状态已失效，请重新登录。",
  login_required: "请使用测试账号登录。",
  account_service_unavailable: "暂时无法连接账号服务，请检查网络后重试。",
  account_gateway_invalid_response: "账号服务返回异常，请稍后重试。",
  invalid_assigned_credential: "账号分配的翻译凭据无效，请联系管理员。",
  account_managed: "当前凭据由测试账号统一管理。",
};

let refreshInFlight: Promise<void> | null = null;
let syncInFlight: Promise<void> | null = null;

export function describeAccountError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.message && error.message !== error.code) return error.message;
    return ERROR_MESSAGES[error.code] || `账号服务请求失败（${error.code}）`;
  }
  if (error instanceof Error) {
    if (error.message.includes("sidecar_not_ready")) {
      return "本地翻译服务仍在启动，请稍候重试。";
    }
    return error.message || "账号服务请求失败。";
  }
  return "账号服务请求失败。";
}

export const useAccountStore = create<AccountState>((set, get) => ({
  phase: "idle",
  session: null,
  error: "",
  busy: false,

  refreshAccount: async () => {
    const current = get();
    if (refreshInFlight) return refreshInFlight;
    if (current.phase === "checking") return;
    set({ phase: "checking", error: "", busy: true });
    refreshInFlight = (async () => {
      try {
        const session = await getAccountSession(true);
        if (session.authenticated) {
          set({
            phase: "authenticated",
            session,
            error: "",
            busy: false,
          });
        } else {
          const unavailable = session.error === "account_service_unavailable";
          set({
            phase: unavailable ? "error" : "unauthenticated",
            session: null,
            error:
              session.error && session.error !== "login_required"
                ? session.message ||
                  ERROR_MESSAGES[session.error] ||
                  "请重新登录。"
                : "",
            busy: false,
          });
        }
      } catch (error) {
        set({
          phase: "error",
          session: null,
          error: describeAccountError(error),
          busy: false,
        });
      } finally {
        refreshInFlight = null;
      }
    })();
    return refreshInFlight;
  },

  syncAccount: async () => {
    if (syncInFlight) return syncInFlight;
    if (get().phase !== "authenticated") return;
    syncInFlight = (async () => {
      try {
        const session = await getAccountSession(true);
        if (session.authenticated) {
          set({
            phase: "authenticated",
            session,
            error: "",
          });
          return;
        }
        const unavailable = session.error === "account_service_unavailable";
        set({
          phase: unavailable ? "error" : "unauthenticated",
          session: null,
          error:
            session.error && session.error !== "login_required"
              ? session.message ||
                ERROR_MESSAGES[session.error] ||
                "账号状态已更新，请重新登录。"
              : "",
        });
      } catch {
        // Keep the current authenticated session on transient sync failures.
      } finally {
        syncInFlight = null;
      }
    })();
    return syncInFlight;
  },

  login: async (username, password) => {
    if (!username.trim() || !password) {
      set({ error: "请输入账号和密码。", phase: "unauthenticated" });
      return false;
    }
    set({ busy: true, error: "", phase: "unauthenticated" });
    try {
      const session = await loginAccount(username.trim(), password);
      if (!session.authenticated) {
        set({
          busy: false,
          session: null,
          error:
            session.message ||
            ERROR_MESSAGES[session.error || ""] ||
            "登录失败，请重试。",
        });
        return false;
      }
      set({
        busy: false,
        phase: "authenticated",
        session,
        error: "",
      });
      return true;
    } catch (error) {
      set({
        busy: false,
        phase: "unauthenticated",
        session: null,
        error: describeAccountError(error),
      });
      return false;
    }
  },

  logout: async () => {
    if (get().busy) return;
    set({ busy: true, error: "" });
    try {
      await logoutAccount();
    } catch (error) {
      set({ error: describeAccountError(error) });
    } finally {
      set({
        phase: "unauthenticated",
        session: null,
        busy: false,
      });
    }
  },
}));
