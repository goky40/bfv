import { useCallback, useEffect, useRef, useState } from "react";

export type ExternalGameId = "mm2" | "adoptme";
export type ActiveCatalogGame = "bfv" | ExternalGameId;

export interface CompactGameItem {
  s: string;
  n: string;
  c?: string;
  r: string;
  v: number;
  lo?: number;
  hi?: number;
  d: string;
  t: string;
  vs?: Record<string, number>;
  img?: string;
}

export interface MultiGamePricesState {
  mm2: CompactGameItem[];
  adoptme: CompactGameItem[];
  updatedAt: string;
  sourceKind: "site" | "supabase" | "none";
  sources: Partial<Record<ActiveCatalogGame, string>>;
  loading: boolean;
  error: string;
  refresh: () => void;
}

interface PricesFeedPayload {
  schema?: number;
  updated_at?: string;
  sources?: Partial<Record<ActiveCatalogGame, string>>;
  games?: {
    bfv?: CompactGameItem[];
    mm2?: CompactGameItem[];
    adoptme?: CompactGameItem[];
  };
}

const SITE_FEED_URL = "./data/prices.json";
const SUPABASE_FALLBACK_URL =
  "https://rmwvzgikfcelwdgbvsmg.supabase.co/functions/v1/prices?game=all";

function parseFeed(raw: unknown): PricesFeedPayload | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as PricesFeedPayload;
  if (!obj.games || typeof obj.games !== "object") return null;
  return obj;
}

export function formatExternalValue(value: number, gameId: ExternalGameId): string {
  const num = Number(value || 0);
  if (!Number.isFinite(num) || num <= 0) return "0";
  if (gameId === "adoptme") {
    if (num >= 100) return `${num.toLocaleString("en-US", { maximumFractionDigits: 2 })} RP`;
    if (num >= 1) return `${num.toFixed(2).replace(/\.?0+$/, "")} RP`;
    return `${num.toFixed(3).replace(/\.?0+$/, "")} RP`;
  }
  if (num >= 1000) {
    return Math.abs(num - Math.round(num)) < 1e-6
      ? Math.round(num).toLocaleString("en-US")
      : num.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  if (num < 0.01) return num.toFixed(4).replace(/\.?0+$/, "");
  if (Math.abs(num - Math.round(num)) < 1e-6) return String(Math.round(num));
  return num.toFixed(2).replace(/\.?0+$/, "");
}

export function parseDemandScore(demand: string): number {
  const m = /(\d+)/.exec(demand || "");
  if (!m) return 0;
  return Math.max(0, Math.min(10, Number(m[1])));
}

export function useMultiGamePrices(enabled: boolean): MultiGamePricesState {
  const [mm2, setMm2] = useState<CompactGameItem[]>([]);
  const [adoptme, setAdoptme] = useState<CompactGameItem[]>([]);
  const [updatedAt, setUpdatedAt] = useState("");
  const [sourceKind, setSourceKind] = useState<"site" | "supabase" | "none">("none");
  const [sources, setSources] = useState<Partial<Record<ActiveCatalogGame, string>>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const loadedRef = useRef(false);

  const load = useCallback(async (forceBust: boolean) => {
    setLoading(true);
    setError("");
    const suffix = forceBust ? `?t=${Date.now()}` : "";
    try {
      try {
        const siteRes = await fetch(`${SITE_FEED_URL}${suffix}`, {
          cache: forceBust ? "no-store" : "no-cache",
          headers: { Accept: "application/json" },
        });
        if (siteRes.ok) {
          const parsed = parseFeed(await siteRes.json());
          const nextMm2 = parsed?.games?.mm2 ?? [];
          const nextAdopt = parsed?.games?.adoptme ?? [];
          if (nextMm2.length > 0 || nextAdopt.length > 0) {
            setMm2(nextMm2);
            setAdoptme(nextAdopt);
            setUpdatedAt(parsed?.updated_at ?? "");
            setSources(parsed?.sources ?? {});
            setSourceKind("site");
            loadedRef.current = true;
            return;
          }
        }
      } catch {
        // Fall through to Supabase public Edge Function backup.
      }

      const supaRes = await fetch(SUPABASE_FALLBACK_URL, {
        headers: { Accept: "application/json" },
      });
      if (!supaRes.ok) throw new Error(`HTTP ${supaRes.status}`);
      const parsed = parseFeed(await supaRes.json());
      const nextMm2 = parsed?.games?.mm2 ?? [];
      const nextAdopt = parsed?.games?.adoptme ?? [];
      if (nextMm2.length === 0 && nextAdopt.length === 0) {
        throw new Error("Empty price catalog");
      }
      setMm2(nextMm2);
      setAdoptme(nextAdopt);
      setUpdatedAt(parsed?.updated_at ?? "");
      setSources(parsed?.sources ?? {});
      setSourceKind("supabase");
      loadedRef.current = true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load prices");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (enabled && !loadedRef.current) {
      void load(false);
    }
  }, [enabled, load]);

  const refresh = useCallback(() => {
    void load(true);
  }, [load]);

  return { mm2, adoptme, updatedAt, sourceKind, sources, loading, error, refresh };
}
