import { useEffect, useState } from "react";

export type RoutePath = "/overview" | "/accounts" | "/reports" | "/cash-flow" | "/ledger";

export interface AppRoute {
  path: RoutePath;
  params: URLSearchParams;
  rawHash: string;
}

const VALID_ROUTES = new Set<RoutePath>([
  "/overview",
  "/accounts",
  "/reports",
  "/cash-flow",
  "/ledger",
]);

export function parseHashRoute(hash: string): AppRoute {
  const trimmed = hash.startsWith("#") ? hash.slice(1) : hash;
  const [rawPath, rawQuery = ""] = trimmed.split("?", 2);
  const normalizedPath = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
  const path: RoutePath = VALID_ROUTES.has(normalizedPath as RoutePath)
    ? (normalizedPath as RoutePath)
    : "/overview";
  return {
    path,
    params: new URLSearchParams(rawQuery),
    rawHash: hash || "#/overview",
  };
}

export function buildHashHref(
  path: RoutePath,
  params?: Record<string, string | number | boolean | null | undefined>,
): string {
  if (!params) return `#${path}`;
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const qs = search.toString();
  return qs ? `#${path}?${qs}` : `#${path}`;
}

export function navigate(
  path: RoutePath,
  params?: Record<string, string | number | boolean | null | undefined>,
): void {
  const nextHash = buildHashHref(path, params);
  if (window.location.hash !== nextHash) {
    window.location.hash = nextHash;
  }
}

export function useRoute(): AppRoute {
  const [route, setRoute] = useState<AppRoute>(() => parseHashRoute(window.location.hash));

  useEffect(() => {
    const handleHashChange = () => {
      setRoute(parseHashRoute(window.location.hash));
    };
    window.addEventListener("hashchange", handleHashChange);
    // Normalize empty hash to #/overview without polluting history unnecessarily.
    if (!window.location.hash || window.location.hash === "#" || window.location.hash === "#/") {
      window.history.replaceState(null, "", "#/overview");
      setRoute(parseHashRoute("#/overview"));
    }
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  return route;
}
