import { useEffect, useRef, useState } from "react";
import {
  BarChart3,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  Download,
  Landmark,
  LayoutDashboard,
  Loader2,
  LogOut,
  ReceiptText,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import type { FiscalMcpClient } from "../api/mcpClient";
import type { StoredPanelSession } from "../api/types";
import { downloadBase64Csv } from "../lib/download";
import {
  formatDateTimeShanghai,
  formatMonthZh,
  formatSessionRemaining,
  shanghaiCurrentMonth,
  shanghaiCurrentYear,
} from "../lib/format";
import { buildHashHref, type RoutePath } from "../router";

interface NavItem {
  path: RoutePath;
  label: string;
  icon: typeof LayoutDashboard;
}

const NAV_ITEMS: NavItem[] = [
  { path: "/overview", label: "总览", icon: LayoutDashboard },
  { path: "/accounts", label: "账户与负债", icon: Landmark },
  { path: "/reports", label: "收支报告", icon: BarChart3 },
  { path: "/cash-flow", label: "现金流预测", icon: CalendarClock },
  { path: "/ledger", label: "账本流水", icon: ReceiptText },
];

const ROUTE_TITLES: Record<RoutePath, string> = {
  "/overview": "总览",
  "/accounts": "账户与负债",
  "/reports": "收支报告",
  "/cash-flow": "现金流预测",
  "/ledger": "账本流水",
};

interface AppShellProps {
  currentPath: RoutePath;
  session: StoredPanelSession;
  client: FiscalMcpClient;
  dataRevision: number | null;
  refreshing: boolean;
  onRefresh: () => void;
  onLogout: () => Promise<void>;
  children: React.ReactNode;
}

export function AppShell({
  currentPath,
  session,
  client,
  dataRevision,
  refreshing,
  onRefresh,
  onLogout,
  children,
}: AppShellProps) {
  const [exportOpen, setExportOpen] = useState(false);
  const [exportingKey, setExportingKey] = useState<"month" | "year" | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [toast, setToast] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const currentMonth = shanghaiCurrentMonth();
  const currentYear = shanghaiCurrentYear();

  useEffect(() => {
    if (!exportOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setExportOpen(false);
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setExportOpen(false);
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, [exportOpen]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const handleExport = async (kind: "month" | "year") => {
    if (exportingKey) return;
    setExportingKey(kind);
    const period = kind === "month" ? currentMonth : currentYear;
    try {
      const result = await client.exportReport(kind, period);
      const filename =
        kind === "month" ? `fiscal-monthly-${period}.csv` : `fiscal-yearly-${period}.csv`;
      downloadBase64Csv(result.content_base64, filename);
      setExportOpen(false);
      setToast({ kind: "ok", text: `已导出 ${filename}` });
    } catch (err) {
      const message = err instanceof Error ? err.message : "导出失败，请重试。";
      setToast({ kind: "error", text: message });
    } finally {
      setExportingKey(null);
    }
  };

  const handleLogoutClick = async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
    }
  };

  const sessionExpiryText = session.session_expires_at
    ? `${formatSessionRemaining(session.session_expires_at)}（${formatDateTimeShanghai(session.session_expires_at)}）`
    : "空闲 7 天 / 最长 30 天有效";

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="主导航">
        <div className="sidebar-header">
          <div className="brand-mark brand-mark--sm" aria-hidden="true">
            F
          </div>
          <span className="sidebar-brand-name">Fiscal</span>
          <span className="sidebar-version-pill">V2.5</span>
        </div>

        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = currentPath === item.path;
            return (
              <a
                key={item.path}
                href={buildHashHref(item.path)}
                className={`sidebar-nav-link${active ? " sidebar-nav-link--active" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                <Icon size={17} strokeWidth={active ? 2.1 : 1.8} />
                <span>{item.label}</span>
              </a>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-status-box">
            <div className="sidebar-readonly-row">
              <ShieldCheck size={14} />
              <span>纯只读工作台</span>
            </div>
            <div className="sidebar-session-meta">
              <div>{sessionExpiryText}</div>
              <div>写入操作由 Agent 统一执行</div>
            </div>
          </div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-left">
            <h1 className="topbar-title">{ROUTE_TITLES[currentPath]}</h1>
            <span className="topbar-context">
              {formatMonthZh(currentMonth)} · Asia/Shanghai · CNY
            </span>
          </div>

          <div className="topbar-actions">
            <div className="rev-badge num" title="账本当前数据版本号">
              <span className="rev-dot" aria-hidden="true" />
              <span>{dataRevision !== null ? `rev #${dataRevision}` : "同步中"}</span>
            </div>

            <button
              type="button"
              className="topbar-btn"
              onClick={onRefresh}
              disabled={refreshing}
              title="清除读缓存并从服务端刷新"
            >
              <RefreshCw size={14} className={refreshing ? "spin" : undefined} />
              <span>刷新</span>
            </button>

            <div className="dropdown-anchor" ref={dropdownRef}>
              <button
                type="button"
                className="topbar-btn"
                aria-haspopup="menu"
                aria-expanded={exportOpen}
                onClick={() => setExportOpen((prev) => !prev)}
              >
                <Download size={14} />
                <span>导出 CSV</span>
                <ChevronDown size={13} />
              </button>

              {exportOpen && (
                <div className="dropdown-menu" role="menu">
                  <div className="dropdown-heading">快捷导出报告</div>
                  <button
                    type="button"
                    role="menuitem"
                    className="dropdown-item"
                    disabled={exportingKey !== null}
                    onClick={() => handleExport("month")}
                  >
                    <span>本月月报 CSV</span>
                    <span className="dropdown-item-meta num">
                      {exportingKey === "month" ? (
                        <Loader2 size={13} className="spin" />
                      ) : (
                        currentMonth
                      )}
                    </span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="dropdown-item"
                    disabled={exportingKey !== null}
                    onClick={() => handleExport("year")}
                  >
                    <span>本年年报 CSV</span>
                    <span className="dropdown-item-meta num">
                      {exportingKey === "year" ? (
                        <Loader2 size={13} className="spin" />
                      ) : (
                        currentYear
                      )}
                    </span>
                  </button>
                </div>
              )}
            </div>

            <button
              type="button"
              className="topbar-btn topbar-btn--danger"
              onClick={handleLogoutClick}
              disabled={loggingOut}
            >
              {loggingOut ? <Loader2 size={14} className="spin" /> : <LogOut size={14} />}
              <span>退出</span>
            </button>
          </div>
        </header>

        <main className="content-container">{children}</main>
      </div>

      {toast && (
        <div
          className={`toast-banner${toast.kind === "error" ? " toast-banner--error" : ""}`}
          role="status"
        >
          {toast.kind === "ok" && <CheckCircle2 size={15} />}
          <span>{toast.text}</span>
        </div>
      )}
    </div>
  );
}
