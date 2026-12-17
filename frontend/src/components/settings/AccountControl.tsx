import { LogOut, ShieldCheck, WifiOff } from "lucide-react";
import { useState } from "react";
import { useAccountStore } from "../../store/accountStore";
import { IS_ACCOUNT_EDITION } from "../../shared/buildEdition";

export function AccountControl() {
  if (!IS_ACCOUNT_EDITION) {
    return null;
  }
  return <AccountEditionControl />;
}

function AccountEditionControl() {
  const session = useAccountStore((state) => state.session);
  const busy = useAccountStore((state) => state.busy);
  const logout = useAccountStore((state) => state.logout);
  const [confirming, setConfirming] = useState(false);
  const displayName =
    session?.account?.display_name || session?.account?.username || "测试账号";
  const username = session?.account?.username || "";
  const keyMask = session?.credential?.key_mask || "";
  const keyLabel = session?.credential?.label || "";
  const credentialProvider = session?.credential?.provider || "";
  const credentialType =
    credentialProvider === "aidge_bidirectional"
      ? "双向 AccessKey"
      : credentialProvider === "qwen"
        ? "DashScope Key"
        : "";

  const performSwitch = async () => {
    if (busy) return;
    setConfirming(false);
    await logout();
  };

  return (
    <section className="settings-account-control" aria-label="当前测试账号">
      <div className="settings-account-control__identity">
        <span className="settings-account-control__avatar" aria-hidden="true">
          <ShieldCheck size={15} />
        </span>
        <span className="settings-account-control__copy">
          <small>专属版测试账号</small>
          <strong title={displayName}>{displayName}</strong>
          <small>
            {username}
            {credentialType ? ` · ${credentialType}` : ""}
            {keyLabel ? ` · ${keyLabel}` : keyMask ? ` · ${keyMask}` : ""}
          </small>
        </span>
      </div>
      {session?.offline ? (
        <p className="settings-account-control__offline" role="status">
          <WifiOff size={13} aria-hidden="true" />
          离线会话 · 使用本机凭据
        </p>
      ) : null}
      <button
        type="button"
        className="settings-account-control__switch"
        disabled={busy}
        onClick={() => {
          if (!busy) setConfirming(true);
        }}
      >
        <LogOut size={14} aria-hidden="true" />
        {busy ? "正在退出…" : "切换账号"}
      </button>
      {confirming ? (
        <div
          className="settings-account-control__confirm"
          role="alertdialog"
          aria-label="确认切换账号"
        >
          <span>切换账号会停止当前实时翻译并退出登录。</span>
          <div>
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              取消
            </button>
            <button
              type="button"
              className="is-primary"
              disabled={busy}
              onClick={() => void performSwitch()}
            >
              确认切换
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
