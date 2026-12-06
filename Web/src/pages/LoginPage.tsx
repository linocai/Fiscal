import { useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowRight, Loader2, Lock, ShieldCheck } from "lucide-react";
import { PanelAuthError, type PanelSessionStore } from "../api/session";
import type { StoredPanelSession } from "../api/types";

interface LoginPageProps {
  sessionStore: PanelSessionStore | null;
  notice?: string | null;
  onAuthenticated: (session: StoredPanelSession) => void;
}

export function LoginPage({ sessionStore, notice, onAuthenticated }: LoginPageProps) {
  const [code, setCode] = useState("");
  const [focused, setFocused] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const handleChange = (raw: string) => {
    const digits = raw.replace(/\D/g, "").slice(0, 6);
    setCode(digits);
    if (errorMsg) setErrorMsg(null);
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLInputElement>) => {
    const pasted = event.clipboardData.getData("text");
    const digits = pasted.replace(/\D/g, "").slice(0, 6);
    if (digits.length > 0) {
      event.preventDefault();
      setCode(digits);
      if (errorMsg) setErrorMsg(null);
    }
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!sessionStore || submitting) return;
    if (code.length !== 6) {
      setErrorMsg("请输入完整的 6 位数字动态验证码。");
      inputRef.current?.focus();
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const session = await sessionStore.login(code);
      onAuthenticated(session);
    } catch (err) {
      if (err instanceof PanelAuthError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg("登录失败，请稍后重试。");
      }
      setCode("");
      window.setTimeout(() => inputRef.current?.focus(), 20);
    } finally {
      setSubmitting(false);
    }
  };

  const activeIndex = focused ? Math.min(code.length, 5) : -1;

  return (
    <div className="login-viewport">
      <main className="login-card">
        <div className="login-brand">
          <div className="brand-mark" aria-hidden="true">
            F
          </div>
          <div>
            <h1 className="login-title">Fiscal 财务工作台</h1>
            <p className="login-subtitle">个人账本桌面分析终端 · V2.5</p>
          </div>
        </div>

        <p className="login-desc">
          请输入 Google Authenticator 中的 6 位动态验证码，验证后将签发桌面只读会话。
        </p>

        {!sessionStore ? (
          <div className="login-alert login-alert--error" role="alert">
            <AlertCircle size={16} style={{ marginTop: 2, flexShrink: 0 }} />
            <div>
              当前环境未配置有效的 MCP 会话端点。请在 <code>runtime-config.js</code> 中设置{" "}
              <code>mode: &quot;session&quot;</code> 与 <code>endpoint</code> 后刷新页面。
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate>
            {notice && !errorMsg && (
              <div className="login-alert login-alert--info" role="status">
                <Lock size={15} style={{ marginTop: 2, flexShrink: 0 }} />
                <span>{notice}</span>
              </div>
            )}

            {errorMsg && (
              <div className="login-alert login-alert--error" role="alert">
                <AlertCircle size={16} style={{ marginTop: 2, flexShrink: 0 }} />
                <span>{errorMsg}</span>
              </div>
            )}

            <label className="totp-field-label" htmlFor="fiscal-totp-input">
              <span>6 位动态验证码</span>
              <span className="totp-field-hint">支持直接粘贴 · 回车提交</span>
            </label>

            <div
              className="totp-input-shell"
              onClick={() => inputRef.current?.focus()}
            >
              <input
                ref={inputRef}
                id="fiscal-totp-input"
                className="totp-hidden-input"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]*"
                maxLength={6}
                value={code}
                disabled={submitting}
                aria-label="6 位动态验证码"
                onFocus={() => setFocused(true)}
                onBlur={() => setFocused(false)}
                onChange={(e) => handleChange(e.target.value)}
                onPaste={handlePaste}
              />
              <div className="totp-boxes" aria-hidden="true">
                {Array.from({ length: 6 }, (_, idx) => {
                  const char = code[idx] ?? "";
                  const isFilled = char !== "";
                  const isActive = idx === activeIndex;
                  const boxClass = [
                    "totp-box",
                    isFilled ? "totp-box--filled" : "",
                    isActive ? "totp-box--active" : "",
                    errorMsg && !isFilled ? "totp-box--error" : "",
                  ]
                    .filter(Boolean)
                    .join(" ");
                  return (
                    <div key={idx} className={boxClass}>
                      {char}
                    </div>
                  );
                })}
              </div>
            </div>

            <button
              type="submit"
              className="login-submit-btn"
              disabled={submitting || code.length !== 6}
            >
              {submitting ? (
                <>
                  <Loader2 size={16} className="spin" />
                  <span>正在验证…</span>
                </>
              ) : (
                <>
                  <span>验证并进入工作台</span>
                  <ArrowRight size={16} />
                </>
              )}
            </button>
          </form>
        )}

        <footer className="login-footer">
          <div className="login-footer-row login-footer-row--strong">
            <ShieldCheck size={15} color="#16654A" />
            <span>纯只读桌面面板 · 空闲 7 天 / 最长 30 天免重登</span>
          </div>
          <div className="login-footer-row">
            <span>所有记账、编辑与导入写入操作均仅由 Agent 审批链路执行。</span>
          </div>
        </footer>
      </main>
    </div>
  );
}
