import {
  ArrowRight,
  Eye,
  EyeOff,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
  UserRound,
  WifiOff,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { BrandMark } from "./WorkspaceChrome";
import { useAccountStore } from "../store/accountStore";
import { IS_ACCOUNT_EDITION } from "../shared/buildEdition";

function BrandHeader() {
  return (
    <header className="account-gate__brand" aria-label="HARRY Translate">
      <BrandMark />
      <span>
        <strong>HARRY</strong>
        <small>Translate · 专属会议版</small>
      </span>
    </header>
  );
}

function LoadingGate() {
  return (
    <main className="account-gate account-gate--centered" aria-busy="true">
      <div className="account-gate__ambient" aria-hidden="true" />
      <BrandHeader />
      <div className="account-gate__loading">
        <LoaderCircle size={24} className="spin" aria-hidden="true" />
        <strong>正在恢复测试账号</strong>
        <small>校验登录状态并载入翻译凭据…</small>
      </div>
    </main>
  );
}

function LoginGate() {
  const phase = useAccountStore((state) => state.phase);
  const busy = useAccountStore((state) => state.busy);
  const error = useAccountStore((state) => state.error);
  const login = useAccountStore((state) => state.login);
  const refreshAccount = useAccountStore((state) => state.refreshAccount);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const isUnavailable = phase === "error";

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const submittedPassword = password;
    setPassword("");
    await login(username, submittedPassword);
  };

  return (
    <main className="account-gate">
      <div className="account-gate__ambient" aria-hidden="true" />
      <BrandHeader />
      <div className="account-gate__layout">
        <section className="account-gate__visual" aria-label="专属会议版">
          <span className="account-gate__eyebrow">
            <ShieldCheck size={15} aria-hidden="true" />
            测试账号 · 密钥托管 · 本机直连
          </span>
          <h1>登录即用，为正式会议保持专注。</h1>
          <p>
            登录后自动载入管理员分配的翻译凭据。音频和字幕仍由本机直接连接阿里云实时翻译，不经过账号服务器中转。
          </p>
          <div className="account-gate__signals" aria-label="账号模式特点">
            <span><i />账号与密钥统一管理</span>
            <span><i />翻译数据本机直连</span>
          </div>
        </section>

        <section className="account-gate__card">
          <div className="account-gate__card-head">
            <h2>{isUnavailable ? "暂时无法连接账号服务" : "登录测试账号"}</h2>
            <p>
              {isUnavailable
                ? "请检查网络连接，或稍后重新尝试。"
                : "使用管理员提供的测试账号，登录成功后即可直接开始同传。"}
            </p>
          </div>

          {isUnavailable ? (
            <div className="account-gate__error" role="alert">
              <WifiOff size={18} aria-hidden="true" />
              <span>{error || "无法连接账号服务。"}</span>
            </div>
          ) : null}

          {phase !== "error" ? (
            <form className="account-gate__form" onSubmit={(event) => void submit(event)}>
              <label className="account-gate__field">
                <span>测试账号</span>
                <span className="account-gate__input">
                  <UserRound size={18} aria-hidden="true" />
                  <input
                    name="username"
                    autoComplete="username"
                    spellCheck={false}
                    autoCapitalize="none"
                    placeholder="请输入管理员分配的账号"
                    value={username}
                    disabled={busy}
                    onChange={(event) => setUsername(event.target.value)}
                  />
                </span>
              </label>
              <label className="account-gate__field">
                <span>登录密码</span>
                <span className="account-gate__input">
                  <LockKeyhole size={18} aria-hidden="true" />
                  <input
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    placeholder="请输入测试账号密码"
                    value={password}
                    disabled={busy}
                    onChange={(event) => setPassword(event.target.value)}
                  />
                  <button
                    type="button"
                    className="account-gate__password-toggle"
                    aria-label={showPassword ? "隐藏密码" : "显示密码"}
                    title={showPassword ? "隐藏密码" : "显示密码"}
                    onClick={() => setShowPassword((value) => !value)}
                  >
                    {showPassword ? (
                      <EyeOff size={17} aria-hidden="true" />
                    ) : (
                      <Eye size={17} aria-hidden="true" />
                    )}
                  </button>
                </span>
              </label>
              {error ? (
                <p className="account-gate__inline-error" role="alert">
                  {error}
                </p>
              ) : null}
              <button
                type="submit"
                className={`account-gate__submit${busy ? " is-busy" : ""}`}
                disabled={busy || !username.trim() || !password}
                aria-busy={busy || undefined}
              >
                {busy ? (
                  <LoaderCircle size={19} className="spin" aria-hidden="true" />
                ) : null}
                <span>{busy ? "正在验证并载入凭据…" : "登录并开始使用"}</span>
                {!busy ? <ArrowRight size={18} aria-hidden="true" /> : null}
              </button>
            </form>
          ) : (
            <button
              type="button"
              className={`account-gate__submit${busy ? " is-busy" : ""}`}
              disabled={busy}
              onClick={() => void refreshAccount()}
            >
              <RefreshCw size={18} aria-hidden="true" />
              <span>重新连接账号服务</span>
            </button>
          )}

          <footer className="account-gate__foot">
            <ShieldCheck size={15} aria-hidden="true" />
            <span>密钥只交给本机翻译服务，不会显示在登录界面或前端日志中。</span>
          </footer>
        </section>
      </div>
    </main>
  );
}

export function AccountGate({ children }: { children: ReactNode }) {
  if (!IS_ACCOUNT_EDITION) {
    return <>{children}</>;
  }
  return <AccountEditionGate>{children}</AccountEditionGate>;
}

function AccountEditionGate({ children }: { children: ReactNode }) {
  const phase = useAccountStore((state) => state.phase);
  const refreshAccount = useAccountStore((state) => state.refreshAccount);
  const syncAccount = useAccountStore((state) => state.syncAccount);

  useEffect(() => {
    if (phase === "idle") {
      void refreshAccount();
    }
  }, [phase, refreshAccount]);

  useEffect(() => {
    if (phase !== "authenticated") return;
    const syncWhenVisible = () => {
      if (document.visibilityState !== "hidden") {
        void syncAccount();
      }
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        syncWhenVisible();
      }
    };
    const timer = window.setInterval(syncWhenVisible, 20_000);
    window.addEventListener("focus", syncWhenVisible);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", syncWhenVisible);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [phase, syncAccount]);

  if (phase === "idle" || phase === "checking") {
    return <LoadingGate />;
  }
  if (phase !== "authenticated") {
    return <LoginGate />;
  }
  return <>{children}</>;
}
