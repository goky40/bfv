import { useCallback, useEffect, useState } from "react";

export type TabId =
  | "catalog"
  | "stock"
  | "calculator"
  | "sellers"
  | "bags"
  | "chat"
  | "safety"
  | "admin";

const ROUTE_TO_TAB: Record<string, TabId> = {
  "/value-list": "catalog",
  "/stock": "stock",
  "/calculator": "calculator",
  "/trades": "sellers",
  "/bags": "bags",
  "/chat": "chat",
  "/safety": "safety",
  "/admin": "admin",
};

const TAB_TO_ROUTE: Record<TabId, string> = {
  catalog: "/value-list",
  stock: "/stock",
  calculator: "/calculator",
  sellers: "/trades",
  bags: "/bags",
  chat: "/chat",
  safety: "/safety",
  admin: "/admin",
};

function isSupabaseOAuthHash(rawHash: string): boolean {
  const h = rawHash || "";
  return (
    h.includes("access_token=") ||
    h.includes("refresh_token=") ||
    h.includes("error_description=")
  );
}

function parseHashState(): {
  activeTab: TabId;
  routePath: string;
  query: URLSearchParams;
  isOAuthHash: boolean;
} {
  const rawHash = window.location.hash || "";
  if (isSupabaseOAuthHash(rawHash)) {
    return {
      activeTab: "catalog",
      routePath: "/value-list",
      query: new URLSearchParams(),
      isOAuthHash: true,
    };
  }

  let body = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  if (!body || body === "/") {
    body = "/value-list";
  } else if (!body.startsWith("/")) {
    body = "/" + body;
  }

  const qIdx = body.indexOf("?");
  const pathPart = (qIdx >= 0 ? body.slice(0, qIdx) : body).toLowerCase() || "/value-list";
  const searchPart = qIdx >= 0 ? body.slice(qIdx + 1) : "";

  const normalizedPath = ROUTE_TO_TAB[pathPart] ? pathPart : "/value-list";
  const activeTab = ROUTE_TO_TAB[normalizedPath] ?? "catalog";
  return {
    activeTab,
    routePath: normalizedPath,
    query: new URLSearchParams(searchPart),
    isOAuthHash: false,
  };
}

export function buildHashUrl(
  routeOrTab: string | TabId,
  queryParams?: Record<string, string | number | null | undefined>
): string {
  let path = String(routeOrTab || "/value-list").trim();
  if (path.startsWith("#")) path = path.slice(1);
  if (path in TAB_TO_ROUTE) {
    path = TAB_TO_ROUTE[path as TabId];
  } else {
    if (!path.startsWith("/")) path = "/" + path;
    if (!ROUTE_TO_TAB[path.toLowerCase()]) {
      path = "/value-list";
    } else {
      path = path.toLowerCase();
    }
  }

  const qs = new URLSearchParams();
  if (queryParams) {
    for (const [k, v] of Object.entries(queryParams)) {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        qs.set(k, String(v));
      }
    }
  }
  const qStr = qs.toString();
  return qStr ? `#${path}?${qStr}` : `#${path}`;
}

export function useHashRoute() {
  const [routeState, setRouteState] = useState(() => parseHashState());

  useEffect(() => {
    // Set default hash only if there is no hash and no pending Supabase OAuth fragment
    if (!window.location.hash && !isSupabaseOAuthHash(window.location.hash)) {
      window.history.replaceState(null, "", "#/value-list");
    }

    const onHashChange = () => {
      setRouteState(parseHashState());
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback(
    (
      routeOrTab: string | TabId,
      queryParams?: Record<string, string | number | null | undefined>
    ) => {
      const nextHash = buildHashUrl(routeOrTab, queryParams);
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash;
      } else {
        setRouteState(parseHashState());
      }
    },
    []
  );

  const setActiveTab = useCallback(
    (tab: TabId) => {
      navigate(TAB_TO_ROUTE[tab] || "/value-list");
    },
    [navigate]
  );

  return {
    activeTab: routeState.activeTab,
    routePath: routeState.routePath,
    query: routeState.query,
    navigate,
    setActiveTab,
  };
}
