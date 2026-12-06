import type { PanelSessionMeta, StoredPanelSession } from "./types";

export const PANEL_SESSION_STORAGE_KEY = "fiscal.panel.session.v2";

export interface PanelLogoutResult {
  serverRevoked: boolean;
  status?: number;
}

export class PanelAuthError extends Error {
  readonly code: string;
  readonly status?: number;

  constructor(code: string, message: string, status?: number) {
    super(message);
    this.name = "PanelAuthError";
    this.code = code;
    this.status = status;
  }
}

const AUTH_ERROR_MESSAGES: Record<string, string> = {
  invalid_totp: "验证码不正确或已过期，请核对认证器当前的 6 位数字。",
  totp_reused: "该验证码刚使用过，请等待下一个 30 秒周期的新验证码。",
  auth_rate_limited: "验证失败次数过多，已触发安全限流，请 5 分钟后再试。",
  totp_unconfigured: "服务端尚未配置 TOTP 密钥，暂无法登录桌面面板。",
  session_expired: "登录会话已过期或已注销，请重新输入验证码登录。",
  unauthorized: "未检测到有效登录凭证，请重新验证登录。",
  invalid_json: "请求格式异常，请刷新页面后重试。",
};

function extractErrorCode(payload: unknown): string | undefined {
  if (!payload || typeof payload !== "object") return undefined;
  const err = (payload as Record<string, unknown>).error;
  if (typeof err === "string") return err;
  if (err && typeof err === "object") {
    const code = (err as Record<string, unknown>).code;
    if (typeof code === "string") return code;
  }
  return undefined;
}

function extractErrorMessage(payload: unknown, fallback: string): string {
  const code = extractErrorCode(payload);
  if (code && AUTH_ERROR_MESSAGES[code]) {
    return AUTH_ERROR_MESSAGES[code];
  }
  if (payload && typeof payload === "object") {
    const err = (payload as Record<string, unknown>).error;
    if (err && typeof err === "object") {
      const msg = (err as Record<string, unknown>).message;
      if (typeof msg === "string" && msg.trim()) return msg;
    }
  }
  return fallback;
}

export function mapAuthErrorMessage(code: string, fallback?: string): string {
  return AUTH_ERROR_MESSAGES[code] ?? fallback ?? "认证失败，请重试。";
}

function parseStoredSession(raw: string | null): StoredPanelSession | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (typeof parsed.session_token !== "string" || !parsed.session_token.trim()) {
      return null;
    }
    return {
      session_token: parsed.session_token,
      label: typeof parsed.label === "string" ? parsed.label : "owner-panel",
      scopes: Array.isArray(parsed.scopes)
        ? parsed.scopes.filter((s): s is string => typeof s === "string")
        : ["read:reports", "read:ledger", "export:reports"],
      issued_at: typeof parsed.issued_at === "string" ? parsed.issued_at : "",
      session_expires_at:
        typeof parsed.session_expires_at === "string" ? parsed.session_expires_at : "",
      absolute_expires_at:
        typeof parsed.absolute_expires_at === "string" ? parsed.absolute_expires_at : "",
    };
  } catch {
    return null;
  }
}

/**
 * Manages the desktop panel's read-only Session token lifecycle:
 * - POST /auth/panel/login
 * - GET  /auth/panel/session
 * - POST /auth/panel/logout
 * Persisted in localStorage (`fiscal.panel.session.v2`) for 7d idle / 30d absolute continuity.
 */
export class PanelSessionStore {
  private memory: StoredPanelSession | null = null;

  constructor(private readonly authBase: string) {
    this.memory = this.readFromStorage();
  }

  private readFromStorage(): StoredPanelSession | null {
    try {
      return parseStoredSession(window.localStorage.getItem(PANEL_SESSION_STORAGE_KEY));
    } catch {
      return this.memory;
    }
  }

  private writeToStorage(session: StoredPanelSession): void {
    this.memory = session;
    try {
      window.localStorage.setItem(PANEL_SESSION_STORAGE_KEY, JSON.stringify(session));
    } catch {
      // Keep in-memory session if storage is blocked.
    }
  }

  getSession(): StoredPanelSession | null {
    if (!this.memory) {
      this.memory = this.readFromStorage();
    }
    return this.memory;
  }

  getToken(): string | null {
    return this.getSession()?.session_token ?? null;
  }

  clear(): void {
    this.memory = null;
    try {
      window.localStorage.removeItem(PANEL_SESSION_STORAGE_KEY);
    } catch {
      // Ignore storage errors.
    }
  }

  /**
   * Exchange a 6-digit TOTP code for a read-only panel Session token.
   */
  async login(code: string): Promise<StoredPanelSession> {
    const cleaned = code.replace(/\s+/g, "");
    if (!/^\d{6}$/.test(cleaned)) {
      throw new PanelAuthError("invalid_totp", "请输入 6 位数字验证码。");
    }

    let response: Response;
    try {
      response = await fetch(`${this.authBase}/auth/panel/login`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ totp: cleaned }),
      });
    } catch {
      throw new PanelAuthError("network_error", "无法连接 Fiscal 服务，请检查网络或服务状态。");
    }

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const errCode = extractErrorCode(payload) ?? "login_failed";
      throw new PanelAuthError(
        errCode,
        extractErrorMessage(payload, `登录失败（HTTP ${response.status}）。`),
        response.status,
      );
    }

    const data = payload as Record<string, unknown>;
    if (typeof data.session_token !== "string" || !data.session_token) {
      throw new PanelAuthError("login_failed", "服务端未返回有效会话令牌，请重试。");
    }

    const session: StoredPanelSession = {
      session_token: data.session_token,
      label: typeof data.label === "string" ? data.label : "owner-panel",
      scopes: Array.isArray(data.scopes)
        ? data.scopes.filter((s): s is string => typeof s === "string")
        : ["export:reports", "read:ledger", "read:reports"],
      issued_at: typeof data.issued_at === "string" ? data.issued_at : "",
      session_expires_at:
        typeof data.session_expires_at === "string" ? data.session_expires_at : "",
      absolute_expires_at:
        typeof data.absolute_expires_at === "string" ? data.absolute_expires_at : "",
    };

    this.writeToStorage(session);
    return session;
  }

  /**
   * Verify stored session on boot via GET /auth/panel/session and refresh expiry metadata.
   * Clears local storage and returns null on 401; rethrows on transient network/5xx errors
   * so the user isn't logged out just because of a temporary hiccup.
   */
  async probe(): Promise<StoredPanelSession | null> {
    const existing = this.getSession();
    if (!existing) return null;

    let response: Response;
    try {
      response = await fetch(`${this.authBase}/auth/panel/session`, {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: `Session ${existing.session_token}`,
        },
      });
    } catch {
      throw new PanelAuthError("network_error", "无法连接 Fiscal 服务，无法验证当前会话。");
    }

    if (response.status === 401) {
      this.clear();
      return null;
    }

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const code = extractErrorCode(payload) ?? "session_probe_failed";
      throw new PanelAuthError(
        code,
        extractErrorMessage(payload, `验证会话失败（HTTP ${response.status}）。`),
        response.status,
      );
    }

    const meta = payload as Partial<PanelSessionMeta>;
    const updated: StoredPanelSession = {
      session_token: existing.session_token,
      label: typeof meta.label === "string" ? meta.label : existing.label,
      scopes: Array.isArray(meta.scopes) ? meta.scopes : existing.scopes,
      issued_at: typeof meta.issued_at === "string" ? meta.issued_at : existing.issued_at,
      session_expires_at:
        typeof meta.session_expires_at === "string"
          ? meta.session_expires_at
          : existing.session_expires_at,
      absolute_expires_at:
        typeof meta.absolute_expires_at === "string"
          ? meta.absolute_expires_at
          : existing.absolute_expires_at,
    };

    this.writeToStorage(updated);
    return updated;
  }

  /**
   * Revoke session on the server and immediately clear localStorage.
   * Returns `{ serverRevoked: true }` only when `/auth/panel/logout` succeeds with HTTP 2xx.
   */
  async logout(): Promise<PanelLogoutResult> {
    const token = this.getToken();
    this.clear();
    if (!token) return { serverRevoked: true };

    try {
      const response = await fetch(`${this.authBase}/auth/panel/logout`, {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: `Session ${token}`,
        },
      });
      if (response.ok) {
        return { serverRevoked: true, status: response.status };
      }
      return { serverRevoked: false, status: response.status };
    } catch {
      // Local token is already cleared; report that server revocation failed.
      return { serverRevoked: false };
    }
  }
}
