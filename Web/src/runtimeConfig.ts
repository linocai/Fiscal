export type FiscalRuntimeMode = "session" | "mock";

export interface RawFiscalRuntimeConfig {
  mode?: string;
  endpoint?: string;
}

export interface ResolvedRuntimeConfig {
  mode: "session";
  endpoint: string;
  authBase: string;
}

declare global {
  interface Window {
    __FISCAL_RUNTIME_CONFIG__?: RawFiscalRuntimeConfig;
  }
}

/**
 * Resolve host-provided runtime configuration.
 *
 * Security rule: in production `mode: "session"`, query parameters such as
 * `?mock` or `?demo` are strictly ignored and no mock data path exists.
 */
export function resolveRuntimeConfig(): ResolvedRuntimeConfig | null {
  const raw = window.__FISCAL_RUNTIME_CONFIG__;
  if (!raw || typeof raw !== "object") {
    return null;
  }

  const endpointRaw = typeof raw.endpoint === "string" ? raw.endpoint.trim() : "";
  if (!endpointRaw) {
    return null;
  }

  if (raw.mode && raw.mode !== "session") {
    return null;
  }

  try {
    const resolved = new URL(endpointRaw, window.location.origin);
    return {
      mode: "session",
      endpoint: resolved.toString(),
      authBase: resolved.origin,
    };
  } catch {
    return null;
  }
}
