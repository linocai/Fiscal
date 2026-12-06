import { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import { FiscalMcpClient } from "./api/mcpClient";
import { PanelAuthError, PanelSessionStore } from "./api/session";
import type { StoredPanelSession } from "./api/types";
import { AppShell } from "./components/AppShell";
import { AccountsPage } from "./pages/AccountsPage";
import { CashFlowPage } from "./pages/CashFlowPage";
import { LedgerPage } from "./pages/LedgerPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ReportsPage } from "./pages/ReportsPage";
import { useRoute } from "./router";
import { resolveRuntimeConfig } from "./runtimeConfig";

export function App() {
  const runtime = useMemo(() => resolveRuntimeConfig(), []);
  const sessionStore = useMemo(
    () => (runtime ? new PanelSessionStore(runtime.authBase) : null),
    [runtime],
  );

  const [booting, setBooting] = useState<boolean>(() => Boolean(sessionStore?.getToken()));
  const [session, setSession] = useState<StoredPanelSession | null>(() =>
    sessionStore ? sessionStore.getSession() : null,
  );
  const [loginNotice, setLoginNotice] = useState<string | null>(null);
  const [dataRevision, setDataRevision] = useState<number | null>(null);
  const [refreshEpoch, setRefreshEpoch] = useState(0);
  const [pageLoading, setPageLoading] = useState(false);

  const route = useRoute();

  const handleUnauthorized = useCallback(() => {
    sessionStore?.clear();
    setSession(null);
    setDataRevision(null);
    setLoginNotice("会话已过期或已注销，请重新输入验证码登录。");
  }, [sessionStore]);

  const mcpClient = useMemo(() => {
    if (!runtime || !sessionStore) return null;
    return new FiscalMcpClient({
      endpoint: runtime.endpoint,
      getToken: () => sessionStore.getToken(),
      onUnauthorized: handleUnauthorized,
      onRevisionChange: (rev) => setDataRevision(rev),
    });
  }, [runtime, sessionStore, handleUnauthorized]);

  // Boot probe: verify stored localStorage session against GET /auth/panel/session
  useEffect(() => {
    if (!sessionStore) {
      setBooting(false);
      return;
    }
    if (!sessionStore.getToken()) {
      setBooting(false);
      return;
    }

    let cancelled = false;
    setBooting(true);
    sessionStore
      .probe()
      .then((verified) => {
        if (cancelled) return;
        if (verified) {
          setSession(verified);
        } else {
          setSession(null);
          setLoginNotice("上次登录会话已过期，请重新验证。");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof PanelAuthError && err.status === 401) {
          setSession(null);
          setLoginNotice(err.message);
        }
      })
      .finally(() => {
        if (!cancelled) setBooting(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sessionStore]);

  const handleAuthenticated = useCallback((nextSession: StoredPanelSession) => {
    setLoginNotice(null);
    setSession(nextSession);
    setRefreshEpoch(0);
  }, []);

  const handleManualRefresh = useCallback(() => {
    mcpClient?.clearCache();
    setRefreshEpoch((prev) => prev + 1);
  }, [mcpClient]);

  const handleLogout = useCallback(async () => {
    mcpClient?.clearCache();
    let serverRevoked = true;
    let failureDetail = "网络异常";
    if (sessionStore) {
      const result = await sessionStore.logout();
      serverRevoked = result.serverRevoked;
      if (!result.serverRevoked && typeof result.status === "number") {
        failureDetail = `HTTP ${result.status}`;
      }
    }
    setSession(null);
    setDataRevision(null);
    setLoginNotice(
      serverRevoked
        ? "已安全退出当前桌面会话。"
        : `已清除本机登录态，但服务端注销请求失败（${failureDetail}），会话将随有效期自动失效。`,
    );
  }, [mcpClient, sessionStore]);

  if (booting) {
    return (
      <div className="login-viewport">
        <div
          className="card"
          style={{
            padding: "22px 28px",
            display: "inline-flex",
            alignItems: "center",
            gap: 12,
            fontSize: 14,
            color: "#4B5563",
          }}
        >
          <Loader2 size={18} className="spin" color="#16654A" />
          <span>正在恢复 Fiscal 会话…</span>
        </div>
      </div>
    );
  }

  if (!runtime || !sessionStore || !mcpClient || !session) {
    return (
      <LoginPage
        sessionStore={sessionStore}
        notice={loginNotice}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const renderActivePage = () => {
    switch (route.path) {
      case "/accounts":
        return (
          <AccountsPage
            client={mcpClient}
            params={route.params}
            refreshEpoch={refreshEpoch}
            onLoadingChange={setPageLoading}
          />
        );
      case "/reports":
        return (
          <ReportsPage
            client={mcpClient}
            params={route.params}
            refreshEpoch={refreshEpoch}
            onLoadingChange={setPageLoading}
          />
        );
      case "/cash-flow":
        return (
          <CashFlowPage
            client={mcpClient}
            params={route.params}
            refreshEpoch={refreshEpoch}
            onLoadingChange={setPageLoading}
          />
        );
      case "/ledger":
        return (
          <LedgerPage
            client={mcpClient}
            params={route.params}
            refreshEpoch={refreshEpoch}
            onLoadingChange={setPageLoading}
          />
        );
      case "/overview":
      default:
        return (
          <OverviewPage
            client={mcpClient}
            refreshEpoch={refreshEpoch}
            onLoadingChange={setPageLoading}
          />
        );
    }
  };

  return (
    <AppShell
      currentPath={route.path}
      session={session}
      client={mcpClient}
      dataRevision={dataRevision}
      refreshing={pageLoading}
      onRefresh={handleManualRefresh}
      onLogout={handleLogout}
    >
      {renderActivePage()}
    </AppShell>
  );
}

export default App;
