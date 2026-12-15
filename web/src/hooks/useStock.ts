import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { supabase } from "../lib/supabase";
import { StockAlertRow, StockSnapshotRow } from "../lib/types";

export function computeNextCycleEndMs(
  cycleEndIso: string | null | undefined,
  cycleHours: 4 | 2,
  nowMs: number
): number {
  if (cycleEndIso) {
    const parsed = Date.parse(cycleEndIso);
    if (Number.isFinite(parsed) && parsed > nowMs) {
      return parsed;
    }
  }
  const d = new Date(nowMs);
  const currentUtcHour = d.getUTCHours();
  const nextBoundaryHour = (Math.floor(currentUtcHour / cycleHours) + 1) * cycleHours;
  const endDate = new Date(
    Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), 0, 0, 0, 0)
  );
  endDate.setUTCHours(nextBoundaryHour);
  return endDate.getTime();
}

export function formatCountdownHhMmSs(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  return [hrs, mins, secs].map((n) => String(n).padStart(2, "0")).join(":");
}

export function useStock(session: Session | null) {
  const [snapshots, setSnapshots] = useState<StockSnapshotRow[]>([]);
  const [alerts, setAlerts] = useState<StockAlertRow[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [syncingLive, setSyncingLive] = useState<boolean>(false);
  const [alertBusySlug, setAlertBusySlug] = useState<string>("");
  const lastRemoteTriggerRef = useRef<number>(0);
  const retryTimersRef = useRef<number[]>([]);

  const userId = session?.user?.id ?? null;

  const loadStockSnapshots = useCallback(async () => {
    try {
      const { data } = await supabase
        .from("stock_snapshots")
        .select("*")
        .order("created_at", { ascending: false })
        .limit(24);
      if (data) {
        setSnapshots(data as StockSnapshotRow[]);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  const loadStockAlerts = useCallback(async () => {
    if (!userId) {
      setAlerts([]);
      return;
    }
    const { data } = await supabase
      .from("stock_alerts")
      .select("*")
      .eq("user_id", userId)
      .order("created_at", { ascending: false });
    if (data) {
      setAlerts(data as StockAlertRow[]);
    }
  }, [userId]);

  useEffect(() => {
    loadStockSnapshots();
    const ch = supabase
      .channel("bfv-stock-snapshots-live")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "stock_snapshots" },
        () => {
          loadStockSnapshots();
        }
      )
      .subscribe();
    return () => {
      supabase.removeChannel(ch);
      for (const tid of retryTimersRef.current) {
        window.clearTimeout(tid);
      }
      retryTimersRef.current = [];
    };
  }, [loadStockSnapshots]);

  useEffect(() => {
    loadStockAlerts();
  }, [loadStockAlerts]);

  const normalHistory = useMemo(
    () => snapshots.filter((s) => s.stock_type === "normal"),
    [snapshots]
  );
  const mirageHistory = useMemo(
    () => snapshots.filter((s) => s.stock_type === "mirage"),
    [snapshots]
  );

  const normalCurrent = useMemo(
    () => normalHistory.find((s) => s.is_current) ?? normalHistory[0] ?? null,
    [normalHistory]
  );
  const mirageCurrent = useMemo(
    () => mirageHistory.find((s) => s.is_current) ?? mirageHistory[0] ?? null,
    [mirageHistory]
  );

  const normalPrevious = useMemo(() => {
    if (!normalCurrent) return null;
    return normalHistory.find((s) => s.id !== normalCurrent.id) ?? null;
  }, [normalHistory, normalCurrent]);

  const miragePrevious = useMemo(() => {
    if (!mirageCurrent) return null;
    return mirageHistory.find((s) => s.id !== mirageCurrent.id) ?? null;
  }, [mirageHistory, mirageCurrent]);

  const requestLiveRefresh = useCallback(
    async (force = false): Promise<void> => {
      await loadStockSnapshots();
      if (!userId) return;

      const nowMs = Date.now();
      const normalEnd = normalCurrent?.cycle_end ? Date.parse(normalCurrent.cycle_end) : 0;
      const mirageEnd = mirageCurrent?.cycle_end ? Date.parse(mirageCurrent.cycle_end) : 0;
      const isStale =
        !normalCurrent ||
        !mirageCurrent ||
        !Number.isFinite(normalEnd) ||
        normalEnd <= nowMs ||
        !Number.isFinite(mirageEnd) ||
        mirageEnd <= nowMs;

      if (!force && !isStale) return;
      if (nowMs - lastRemoteTriggerRef.current < 90_000) return;

      lastRemoteTriggerRef.current = nowMs;
      setSyncingLive(true);
      try {
        await supabase.rpc("bfv_request_stock_refresh");
        for (const tid of retryTimersRef.current) {
          window.clearTimeout(tid);
        }
        const t1 = window.setTimeout(() => {
          void loadStockSnapshots();
        }, 8_000);
        const t2 = window.setTimeout(() => {
          void loadStockSnapshots();
          setSyncingLive(false);
        }, 65_000);
        retryTimersRef.current = [t1, t2];
      } catch {
        setSyncingLive(false);
      }
    },
    [loadStockSnapshots, userId, normalCurrent, mirageCurrent]
  );

  const recentHistory = useMemo(() => snapshots.slice(0, 10), [snapshots]);

  const alertsBySlug = useMemo(() => {
    const m = new Map<string, StockAlertRow>();
    for (const a of alerts) m.set(a.item_slug, a);
    return m;
  }, [alerts]);

  const toggleAlert = useCallback(
    async (slug: string, notifyNormal?: boolean, notifyMirage?: boolean): Promise<boolean> => {
      if (!userId) return false;
      const existing = alertsBySlug.get(slug);
      setAlertBusySlug(slug);
      try {
        // Explicit flags provided: upsert or delete if both false
        if (typeof notifyNormal === "boolean" || typeof notifyMirage === "boolean") {
          const nextNormal = notifyNormal ?? existing?.notify_normal ?? true;
          const nextMirage = notifyMirage ?? existing?.notify_mirage ?? true;
          if (!nextNormal && !nextMirage) {
            if (existing) {
              const { error } = await supabase
                .from("stock_alerts")
                .delete()
                .eq("user_id", userId)
                .eq("item_slug", slug);
              if (!error) {
                setAlerts((prev) => prev.filter((a) => a.item_slug !== slug));
                return true;
              }
            }
            return false;
          }
          const { data, error } = await supabase
            .from("stock_alerts")
            .upsert(
              {
                user_id: userId,
                item_slug: slug,
                notify_normal: nextNormal,
                notify_mirage: nextMirage,
              },
              { onConflict: "user_id,item_slug" }
            )
            .select()
            .single();
          if (!error && data) {
            const row = data as StockAlertRow;
            setAlerts((prev) => [row, ...prev.filter((a) => a.item_slug !== slug)]);
            return true;
          }
          return false;
        }

        // Quick bell toggle: remove if subscribed, else subscribe to both Normal & Mirage
        if (existing) {
          const { error } = await supabase
            .from("stock_alerts")
            .delete()
            .eq("user_id", userId)
            .eq("item_slug", slug);
          if (!error) {
            setAlerts((prev) => prev.filter((a) => a.item_slug !== slug));
            return true;
          }
          return false;
        }

        const { data, error } = await supabase
          .from("stock_alerts")
          .insert({
            user_id: userId,
            item_slug: slug,
            notify_normal: true,
            notify_mirage: true,
          })
          .select()
          .single();
        if (!error && data) {
          const row = data as StockAlertRow;
          setAlerts((prev) => [row, ...prev]);
          return true;
        }
        return false;
      } finally {
        setAlertBusySlug("");
      }
    },
    [userId, alertsBySlug]
  );

  return {
    loading,
    syncingLive,
    snapshots,
    recentHistory,
    normalCurrent,
    mirageCurrent,
    normalPrevious,
    miragePrevious,
    alerts,
    alertsBySlug,
    alertBusySlug,
    toggleAlert,
    refreshStock: loadStockSnapshots,
    requestLiveRefresh,
  };
}
