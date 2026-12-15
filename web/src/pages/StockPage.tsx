import { useEffect, useMemo, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { FruitIcon } from "../components/FruitIcon";
import { TabId } from "../hooks/useHashRoute";
import { computeNextCycleEndMs, formatCountdownHhMmSs } from "../hooks/useStock";
import { computeCashValuation, formatValue } from "../lib/bfvMath";
import { t } from "../lib/i18n";
import {
  CatalogItem,
  Lang,
  StockAlertRow,
  StockRawItem,
  StockSnapshotRow,
} from "../lib/types";

interface UseStockController {
  loading: boolean;
  syncingLive: boolean;
  recentHistory: StockSnapshotRow[];
  normalCurrent: StockSnapshotRow | null;
  mirageCurrent: StockSnapshotRow | null;
  normalPrevious: StockSnapshotRow | null;
  miragePrevious: StockSnapshotRow | null;
  alerts: StockAlertRow[];
  alertsBySlug: Map<string, StockAlertRow>;
  alertBusySlug: string;
  toggleAlert: (
    slug: string,
    notifyNormal?: boolean,
    notifyMirage?: boolean
  ) => Promise<boolean>;
  refreshStock: () => Promise<void>;
  requestLiveRefresh: (force?: boolean) => Promise<void>;
}

function formatRelativeSync(
  iso: string | null | undefined,
  nowMs: number,
  lang: Lang
): string {
  if (!iso) return "—";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "—";
  const diffMin = Math.max(0, Math.floor((nowMs - ts) / 60_000));
  const localStr = new Date(ts).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  let rel = t(lang, "justNowLabel");
  if (diffMin >= 60) {
    rel = `${Math.floor(diffMin / 60)}${t(lang, "hoursAgoLabel")}`;
  } else if (diffMin >= 1) {
    rel = `${diffMin}${t(lang, "minsAgoLabel")}`;
  }
  return `${rel} (${localStr})`;
}

function formatUtcAndLocal(ms: number): { local: string; utc: string } {
  const d = new Date(ms);
  const local = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const utc = `${String(d.getUTCHours()).padStart(2, "0")}:${String(
    d.getUTCMinutes()
  ).padStart(2, "0")} UTC`;
  return { local, utc };
}

function resolveSnapshotEntries(
  snapshot: StockSnapshotRow | null,
  catalogMap: Map<string, CatalogItem>,
  catalog: CatalogItem[]
): Array<{
  slug: string;
  name: string;
  arabicName: string;
  iconUrl: string;
  beliPrice: number;
  robuxPrice: number;
  bfvValue: number;
  demand: number;
}> {
  if (!snapshot) return [];
  const rawBySlug = new Map<string, StockRawItem>();
  for (const r of snapshot.raw_items ?? []) {
    const rSlug = (r?.slug || "").trim().toLowerCase();
    if (rSlug) rawBySlug.set(rSlug, r);
  }

  const bySlugLower = new Map<string, CatalogItem>();
  const byNameLower = new Map<string, CatalogItem>();
  for (const c of catalog) {
    const sLow = (c.slug || "").trim().toLowerCase();
    if (sLow) bySlugLower.set(sLow, c);
    const nLow = (c.name || "").trim().toLowerCase();
    if (nLow) byNameLower.set(nLow, c);
  }

  const slugs =
    snapshot.item_slugs?.length > 0
      ? snapshot.item_slugs
      : Array.from(rawBySlug.keys());

  return slugs.map((rawItemSlug) => {
    const normSlug = String(rawItemSlug || "").trim().toLowerCase();
    const strippedSlug = normSlug.replace(/-fruit$/, "");
    const raw = rawBySlug.get(normSlug) || rawBySlug.get(strippedSlug);
    const cat =
      catalogMap.get(normSlug) ||
      bySlugLower.get(normSlug) ||
      bySlugLower.get(strippedSlug) ||
      (raw?.name ? byNameLower.get(raw.name.trim().toLowerCase()) : undefined);
    const resolvedSlug = cat?.slug || strippedSlug || normSlug;
    const beliPrice = raw?.beli_price || cat?.beli_price || 0;
    const robuxPrice = raw?.robux_price || cat?.robux_price || 0;
    return {
      slug: resolvedSlug,
      name: cat?.name || raw?.name || resolvedSlug,
      arabicName: cat?.arabic_name || "",
      iconUrl: cat?.icon_url || `./icons/${resolvedSlug}.png`,
      beliPrice,
      robuxPrice,
      bfvValue: cat?.physical_value || 0,
      demand: cat?.demand || 0,
    };
  });
}

export function StockPage({
  lang,
  catalog,
  catalogMap,
  session,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  stock,
  onRequireLogin,
  onNavigate,
}: {
  lang: Lang;
  catalog: CatalogItem[];
  catalogMap: Map<string, CatalogItem>;
  session: Session | null;
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  stock: UseStockController;
  onRequireLogin: () => void;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
}) {
  const [alertsDrawerOpen, setAlertsDrawerOpen] = useState(false);
  const [newAlertSlug, setNewAlertSlug] = useState("kitsune");
  const [historyFilter, setHistoryFilter] = useState<"all" | "normal" | "mirage">("all");
  const [historyOpen, setHistoryOpen] = useState(true);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, []);

  const normalEndMs = computeNextCycleEndMs(stock.normalCurrent?.cycle_end, 4, nowMs);
  const mirageEndMs = computeNextCycleEndMs(stock.mirageCurrent?.cycle_end, 2, nowMs);
  const normalCountdown = formatCountdownHhMmSs(normalEndMs - nowMs);
  const mirageCountdown = formatCountdownHhMmSs(mirageEndMs - nowMs);

  const isNormalStale =
    !stock.normalCurrent?.cycle_end ||
    !Number.isFinite(Date.parse(stock.normalCurrent.cycle_end)) ||
    Date.parse(stock.normalCurrent.cycle_end) <= nowMs;
  const isMirageStale =
    !stock.mirageCurrent?.cycle_end ||
    !Number.isFinite(Date.parse(stock.mirageCurrent.cycle_end)) ||
    Date.parse(stock.mirageCurrent.cycle_end) <= nowMs;

  useEffect(() => {
    const id = window.setInterval(() => {
      void stock.refreshStock();
    }, 60_000);
    return () => window.clearInterval(id);
  }, [stock.refreshStock]);

  useEffect(() => {
    if (isNormalStale || isMirageStale) {
      void stock.requestLiveRefresh(false);
    }
  }, [isNormalStale, isMirageStale, stock.requestLiveRefresh]);

  const normalPrevSet = useMemo(
    () => new Set(stock.normalPrevious?.item_slugs ?? []),
    [stock.normalPrevious]
  );
  const miragePrevSet = useMemo(
    () => new Set(stock.miragePrevious?.item_slugs ?? []),
    [stock.miragePrevious]
  );

  const normalEntries = useMemo(
    () => resolveSnapshotEntries(stock.normalCurrent, catalogMap, catalog),
    [stock.normalCurrent, catalogMap, catalog]
  );
  const mirageEntries = useMemo(
    () => resolveSnapshotEntries(stock.mirageCurrent, catalogMap, catalog),
    [stock.mirageCurrent, catalogMap, catalog]
  );

  const normalTimes = formatUtcAndLocal(normalEndMs);
  const mirageTimes = formatUtcAndLocal(mirageEndMs);

  const filteredHistory = useMemo(
    () =>
      stock.recentHistory.filter((snap) =>
        historyFilter === "all" ? true : snap.stock_type === historyFilter
      ),
    [stock.recentHistory, historyFilter]
  );

  const fruitCatalog = useMemo(
    () => catalog.filter((c) => c.category === "Fruits"),
    [catalog]
  );

  async function handleCardBellClick(slug: string) {
    if (!session?.user) {
      onRequireLogin();
      return;
    }
    await stock.toggleAlert(slug);
  }

  function renderDealerGrid(
    title: string,
    subtitle: string,
    accentClass: string,
    entries: ReturnType<typeof resolveSnapshotEntries>,
    prevSet: Set<string>,
    hasPrev: boolean
  ) {
    return (
      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <div>
            <h3 style={{ margin: 0 }} className={accentClass}>
              {title}
            </h3>
            <div className="muted">{subtitle}</div>
          </div>
          <span className="badge badge-neutral">
            {entries.length} {t(lang, "itemsCountLabel")}
          </span>
        </div>

        {entries.length === 0 ? (
          <div className="muted" style={{ padding: 14 }}>
            {stock.loading ? t(lang, "stockLoading") : t(lang, "stockEmpty")}
          </div>
        ) : (
          <div className="stock-grid">
            {entries.map((entry) => {
              const isNew = hasPrev && !prevSet.has(entry.slug);
              const isHighImpact =
                entry.demand >= 7 || entry.bfvValue >= 10_000_000;
              const cv = computeCashValuation(
                entry.bfvValue,
                kitsuneBfv,
                anchorEgp,
                usdtEgp
              );
              const alertRow = stock.alertsBySlug.get(entry.slug);
              const busy = stock.alertBusySlug === entry.slug;

              return (
                <article
                  key={entry.slug}
                  className={`stock-item-card ${isNew ? "is-new" : ""}`}
                >
                  <div className="controls-row" style={{ justifyContent: "space-between", flexWrap: "nowrap" }}>
                    <div className="controls-row" style={{ gap: 8, flexWrap: "nowrap", minWidth: 0 }}>
                      <FruitIcon
                        slug={entry.slug}
                        name={entry.name}
                        iconUrl={entry.iconUrl}
                        size={36}
                      />
                      <div style={{ minWidth: 0 }}>
                        <strong
                          style={{ display: "block", cursor: "pointer" }}
                          onClick={() => onNavigate("/value-list", { q: entry.name })}
                        >
                          {entry.name}
                        </strong>
                        {entry.arabicName && (
                          <span className="muted" style={{ fontSize: "0.76rem" }}>
                            {entry.arabicName}
                          </span>
                        )}
                      </div>
                    </div>

                    <button
                      type="button"
                      disabled={busy}
                      className={`btn stock-bell-btn ${alertRow ? "subscribed" : ""}`}
                      title={
                        session?.user
                          ? alertRow
                            ? t(lang, "alertActiveTitle")
                            : t(lang, "alertAddTitle")
                          : t(lang, "signInForAlerts")
                      }
                      onClick={() => handleCardBellClick(entry.slug)}
                    >
                      {alertRow ? "🔔" : "🔕"}
                    </button>
                  </div>

                  <div className="controls-row" style={{ gap: 5, marginTop: 8 }}>
                    {isNew && <span className="badge badge-hot">✨ {t(lang, "newInStockBadge")}</span>}
                    {isHighImpact && (
                      <span className="badge badge-amber">
                        📉 {t(lang, "stockMarketImpact")}
                      </span>
                    )}
                  </div>

                  <div className="stock-stats-grid">
                    <div>
                      <div className="muted" style={{ fontSize: "0.72rem" }}>Beli</div>
                      <strong>
                        {entry.beliPrice > 0 ? `$${formatValue(entry.beliPrice)}` : "—"}
                      </strong>
                    </div>
                    {entry.robuxPrice > 0 && (
                      <div>
                        <div className="muted" style={{ fontSize: "0.72rem" }}>Robux</div>
                        <strong>{entry.robuxPrice.toLocaleString()} R$</strong>
                      </div>
                    )}
                    <div>
                      <div className="muted" style={{ fontSize: "0.72rem" }}>BFV</div>
                      <strong className="gold">
                        {entry.bfvValue > 0 ? formatValue(entry.bfvValue) : "—"}
                      </strong>
                    </div>
                    <div>
                      <div className="muted" style={{ fontSize: "0.72rem" }}>
                        {t(lang, "colDemand")}
                      </div>
                      <strong>{entry.demand > 0 ? `${entry.demand}/10` : "—"}</strong>
                    </div>
                  </div>

                  {cv.fairEgp > 0 && (
                    <div className="muted" style={{ marginTop: 6, fontSize: "0.78rem" }}>
                      💵 {cv.fairEgp.toFixed(1)} EGP (${cv.fairUsdt.toFixed(2)})
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    );
  }

  return (
    <>
      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0 }} className="gold">
              {t(lang, "stockPageTitle")}
            </h3>
            <div className="muted">{t(lang, "stockPageSub")}</div>
          </div>

          <div className="controls-row">
            <button
              type="button"
              className={`btn ${alertsDrawerOpen ? "btn-primary" : ""}`}
              onClick={() => setAlertsDrawerOpen((v) => !v)}
            >
              🔔 {t(lang, "manageAlertsBtn")} ({stock.alerts.length})
            </button>
            <button
              type="button"
              className="btn"
              disabled={stock.syncingLive}
              onClick={() => void stock.requestLiveRefresh(true)}
            >
              🔄 {stock.syncingLive ? t(lang, "stockRefreshingBtn") : t(lang, "refreshBtn")}
            </button>
          </div>
        </div>

        <div className="stock-timers-grid">
          <div className="stock-timer-card normal">
            <div className="controls-row" style={{ justifyContent: "space-between" }}>
              <span className="badge badge-hot">{t(lang, "normalCycleTag")}</span>
              <span className="muted">
                {normalEntries.length} {t(lang, "itemsCountLabel")}
              </span>
            </div>
            <div className="stock-timer-title">{t(lang, "normalStockTitle")}</div>
            <div className="stock-countdown">{normalCountdown}</div>
            <div className="muted" style={{ fontSize: "0.82rem" }}>
              {t(lang, "nextResetLabel")}: <strong>{normalTimes.local}</strong> ({normalTimes.utc})
            </div>
            <div className="stock-sync-meta">
              <span className={isNormalStale ? "badge badge-amber" : "badge-live-dot"}>
                {isNormalStale ? `⏳ ${t(lang, "stockSyncingBadge")}` : `● ${t(lang, "stockLiveBadge")}`}
              </span>
              <span>
                {t(lang, "stockLastSynced")}:{" "}
                {formatRelativeSync(
                  stock.normalCurrent?.checked_at || stock.normalCurrent?.created_at,
                  nowMs,
                  lang
                )}
              </span>
            </div>
          </div>

          <div className="stock-timer-card mirage">
            <div className="controls-row" style={{ justifyContent: "space-between" }}>
              <span className="badge badge-gold">{t(lang, "mirageCycleTag")}</span>
              <span className="muted">
                {mirageEntries.length} {t(lang, "itemsCountLabel")}
              </span>
            </div>
            <div className="stock-timer-title">{t(lang, "mirageStockTitle")}</div>
            <div className="stock-countdown">{mirageCountdown}</div>
            <div className="muted" style={{ fontSize: "0.82rem" }}>
              {t(lang, "nextResetLabel")}: <strong>{mirageTimes.local}</strong> ({mirageTimes.utc})
            </div>
            <div className="stock-sync-meta">
              <span className={isMirageStale ? "badge badge-amber" : "badge-live-dot"}>
                {isMirageStale ? `⏳ ${t(lang, "stockSyncingBadge")}` : `● ${t(lang, "stockLiveBadge")}`}
              </span>
              <span>
                {t(lang, "stockLastSynced")}:{" "}
                {formatRelativeSync(
                  stock.mirageCurrent?.checked_at || stock.mirageCurrent?.created_at,
                  nowMs,
                  lang
                )}
              </span>
            </div>
          </div>
        </div>

        {alertsDrawerOpen && (
          <div className="stock-alerts-drawer">
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
              <strong className="gold">{t(lang, "manageAlertsBtn")}</strong>
              <button
                type="button"
                className="btn"
                style={{ padding: "3px 8px" }}
                onClick={() => setAlertsDrawerOpen(false)}
              >
                ✕
              </button>
            </div>

            {!session?.user ? (
              <div className="controls-row" style={{ justifyContent: "space-between" }}>
                <span className="muted">{t(lang, "signInForAlerts")}</span>
                <button type="button" className="btn btn-primary" onClick={onRequireLogin}>
                  {t(lang, "signInGoogle")}
                </button>
              </div>
            ) : (
              <>
                <div className="controls-row" style={{ marginBottom: 10 }}>
                  <select
                    value={newAlertSlug}
                    onChange={(e) => setNewAlertSlug(e.target.value)}
                  >
                    {fruitCatalog.map((f) => (
                      <option key={f.slug} value={f.slug}>
                        {f.name} {f.arabic_name ? `(${f.arabic_name})` : ""}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn btn-green"
                    onClick={() => stock.toggleAlert(newAlertSlug, true, true)}
                  >
                    ➕ {t(lang, "addAlertBtn")}
                  </button>
                </div>

                {stock.alerts.length === 0 ? (
                  <div className="muted">{t(lang, "noAlertsYet")}</div>
                ) : (
                  <div className="stock-alerts-list">
                    {stock.alerts.map((al) => {
                      const cat = catalogMap.get(al.item_slug);
                      return (
                        <div key={al.id} className="stock-alert-row">
                          <div className="controls-row" style={{ gap: 8 }}>
                            <FruitIcon
                              slug={al.item_slug}
                              name={cat?.name || al.item_slug}
                              iconUrl={cat?.icon_url}
                              size={24}
                            />
                            <strong>{cat?.name || al.item_slug}</strong>
                          </div>
                          <div className="controls-row" style={{ gap: 8 }}>
                            <label className="controls-row" style={{ gap: 4, fontSize: "0.82rem" }}>
                              <input
                                type="checkbox"
                                checked={al.notify_normal}
                                onChange={(e) =>
                                  stock.toggleAlert(
                                    al.item_slug,
                                    e.target.checked,
                                    al.notify_mirage
                                  )
                                }
                              />
                              Normal
                            </label>
                            <label className="controls-row" style={{ gap: 4, fontSize: "0.82rem" }}>
                              <input
                                type="checkbox"
                                checked={al.notify_mirage}
                                onChange={(e) =>
                                  stock.toggleAlert(
                                    al.item_slug,
                                    al.notify_normal,
                                    e.target.checked
                                  )
                                }
                              />
                              Mirage
                            </label>
                            <button
                              type="button"
                              className="btn btn-danger"
                              style={{ padding: "3px 8px", fontSize: "0.76rem" }}
                              onClick={() => stock.toggleAlert(al.item_slug, false, false)}
                            >
                              🗑️
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </section>

      {renderDealerGrid(
        `🟢 ${t(lang, "normalStockTitle")}`,
        t(lang, "normalStockDesc"),
        "green",
        normalEntries,
        normalPrevSet,
        Boolean(stock.normalPrevious)
      )}

      {renderDealerGrid(
        `🏝️ ${t(lang, "mirageStockTitle")}`,
        t(lang, "mirageStockDesc"),
        "gold",
        mirageEntries,
        miragePrevSet,
        Boolean(stock.miragePrevious)
      )}

      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: historyOpen ? 10 : 0 }}>
          <div className="controls-row">
            <h4 style={{ margin: 0 }} className="gold">
              📜 {t(lang, "stockHistoryTitle")}
            </h4>
            {historyOpen && (
              <div className="controls-row" style={{ gap: 6 }}>
                {(["all", "normal", "mirage"] as const).map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    className={`chip-btn small ${historyFilter === kind ? "active" : ""}`}
                    onClick={() => setHistoryFilter(kind)}
                  >
                    {kind === "all"
                      ? t(lang, "filterAll")
                      : kind === "normal"
                      ? "Normal"
                      : "Mirage"}
                  </button>
                ))}
              </div>
            )}
          </div>
          <button
            type="button"
            className="btn"
            onClick={() => setHistoryOpen((v) => !v)}
          >
            {historyOpen ? "▲" : "▼"}
          </button>
        </div>

        {historyOpen && (
          <div className="stock-history-list">
            {filteredHistory.length === 0 ? (
              <div className="muted">{t(lang, "stockEmpty")}</div>
            ) : (
              filteredHistory.map((snap) => {
                const tsMs = Date.parse(snap.cycle_start || snap.created_at);
                const times = Number.isFinite(tsMs)
                  ? formatUtcAndLocal(tsMs)
                  : { local: snap.created_at, utc: "" };
                const entries = resolveSnapshotEntries(snap, catalogMap, catalog);
                return (
                  <div key={snap.id} className="stock-history-row">
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                      <div className="controls-row" style={{ gap: 6 }}>
                        <span
                          className={`badge ${
                            snap.stock_type === "mirage" ? "badge-gold" : "badge-hot"
                          }`}
                        >
                          {snap.stock_type === "mirage" ? "Mirage" : "Normal"}
                        </span>
                        {snap.is_current && (
                          <span className="badge badge-hot">{t(lang, "liveNowBadge")}</span>
                        )}
                      </div>
                      <span className="muted" style={{ fontSize: "0.78rem" }}>
                        {new Date(tsMs).toLocaleDateString()} {times.local} ({times.utc})
                      </span>
                    </div>
                    <div className="controls-row" style={{ gap: 8 }}>
                      {entries.map((it) => (
                        <span key={`${snap.id}-${it.slug}`} className="stock-history-pill">
                          <FruitIcon
                            slug={it.slug}
                            name={it.name}
                            iconUrl={it.iconUrl}
                            size={18}
                          />
                          {it.name}
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </section>
    </>
  );
}
