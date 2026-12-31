import { useEffect, useMemo, useState } from "react";
import { AndroidDownloadCard } from "../components/AndroidDownloadCard";
import { ExternalGameValuesView } from "../components/ExternalGameValuesView";
import { FruitIcon, StyledUserName } from "../components/FruitIcon";
import { ActiveCatalogGame, useMultiGamePrices } from "../hooks/useMultiGamePrices";
import { TabId } from "../hooks/useHashRoute";
import {
  formatValue,
  itemValueForMode,
  resolveItemCashValuation,
  trendColorClass,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { CatalogItem, Lang, MarketListingRow, ProfileRow } from "../lib/types";

type SortKey = "val_desc" | "val_asc" | "demand_desc" | "change_7d" | "name_asc";

const CATEGORY_TABS = ["ALL", "Fruits", "Skins", "Limiteds", "Gamepasses"] as const;
const TREND_CHIPS = [
  "ALL",
  "Overpaid",
  "Doing Well",
  "Recovering",
  "Stable",
  "Underpaid",
  "Declining",
] as const;

export function ValueListPage({
  lang,
  catalog,
  listings,
  profiles,
  priceMode,
  onChangePriceMode,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  searchQuery,
  onChangeSearchQuery,
  fruitHolderStats,
  onNavigate,
  onFindInTrades,
}: {
  lang: Lang;
  catalog: CatalogItem[];
  listings: MarketListingRow[];
  profiles: Record<string, ProfileRow>;
  priceMode: "physical" | "perm";
  onChangePriceMode: (mode: "physical" | "perm") => void;
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  searchQuery: string;
  onChangeSearchQuery: (q: string) => void;
  fruitHolderStats: Map<string, { owners: number; totalUnits: number }>;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
  onFindInTrades: (item: CatalogItem) => void;
}) {
  const [activeGame, setActiveGame] = useState<ActiveCatalogGame>(() => {
    const raw = window.location.hash || "";
    const qIdx = raw.indexOf("?");
    if (qIdx >= 0) {
      const g = new URLSearchParams(raw.slice(qIdx + 1)).get("game")?.toLowerCase();
      if (g === "mm2" || g === "adoptme") return g;
    }
    return "bfv";
  });
  const extFeed = useMultiGamePrices(activeGame !== "bfv");
  const [catFilter, setCatFilter] = useState<string>("ALL");
  const [trendFilter, setTrendFilter] = useState<string>("ALL");
  const [sortBy, setSortBy] = useState<SortKey>("val_desc");

  useEffect(() => {
    const onHash = () => {
      const raw = window.location.hash || "";
      const qIdx = raw.indexOf("?");
      const g = qIdx >= 0 ? new URLSearchParams(raw.slice(qIdx + 1)).get("game")?.toLowerCase() : null;
      if (g === "mm2" || g === "adoptme") setActiveGame(g);
      else if (g === "bfv" || raw.startsWith("#/value-list")) setActiveGame("bfv");
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const switchGame = (gid: ActiveCatalogGame) => {
    setActiveGame(gid);
    onNavigate("/value-list", gid === "bfv" ? undefined : { game: gid });
  };

  const filteredCatalog = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = catalog.filter((it) => {
      if (catFilter !== "ALL" && it.category !== catFilter) return false;
      if (trendFilter !== "ALL") {
        const itTrend = (it.trend || "Stable").trim().toLowerCase();
        if (itTrend !== trendFilter.toLowerCase()) return false;
      }
      if (!q) return true;
      return (
        it.name.toLowerCase().includes(q) ||
        it.slug.toLowerCase().includes(q) ||
        (it.arabic_name || "").toLowerCase().includes(q)
      );
    });

    const sorted = [...list];
    sorted.sort((a, b) => {
      const valA = itemValueForMode(a, priceMode);
      const valB = itemValueForMode(b, priceMode);
      if (sortBy === "val_desc") return valB - valA || a.name.localeCompare(b.name);
      if (sortBy === "val_asc") return valA - valB || a.name.localeCompare(b.name);
      if (sortBy === "demand_desc") {
        const dA = priceMode === "perm" && (a.perm_demand ?? 0) > 0 ? a.perm_demand ?? 0 : a.demand;
        const dB = priceMode === "perm" && (b.perm_demand ?? 0) > 0 ? b.perm_demand ?? 0 : b.demand;
        return dB - dA || valB - valA;
      }
      if (sortBy === "change_7d") {
        const pctA =
          (a.value_7d_ago ?? 0) > 0
            ? ((a.physical_value - (a.value_7d_ago ?? 0)) / (a.value_7d_ago ?? 1)) * 100
            : -9999;
        const pctB =
          (b.value_7d_ago ?? 0) > 0
            ? ((b.physical_value - (b.value_7d_ago ?? 0)) / (b.value_7d_ago ?? 1)) * 100
            : -9999;
        return pctB - pctA || valB - valA;
      }
      return a.name.localeCompare(b.name);
    });
    return sorted;
  }, [catalog, searchQuery, catFilter, trendFilter, sortBy, priceMode]);

  const risingStrip = useMemo(
    () =>
      catalog
        .filter((c) => ["Overpaid", "Doing Well", "Recovering"].includes(c.trend) && c.physical_value > 0)
        .slice(0, 16),
    [catalog]
  );

  const droppingStrip = useMemo(
    () =>
      catalog
        .filter((c) => !["Overpaid", "Doing Well", "Recovering"].includes(c.trend) && c.physical_value > 0)
        .slice(0, 16),
    [catalog]
  );

  return (
    <>
      <AndroidDownloadCard lang={lang} />

      <div className="game-switcher-bar" role="tablist" aria-label={lang === "ar" ? "اختر اللعبة" : "Select game"}>
        <button
          type="button"
          role="tab"
          aria-selected={activeGame === "bfv"}
          className={`game-tab-btn ${activeGame === "bfv" ? "active-bfv" : ""}`}
          onClick={() => switchGame("bfv")}
        >
          🍇 Blox Fruits ({catalog.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeGame === "mm2"}
          className={`game-tab-btn ${activeGame === "mm2" ? "active-mm2" : ""}`}
          onClick={() => switchGame("mm2")}
        >
          🔪 MM2 {extFeed.mm2.length > 0 ? `(${extFeed.mm2.length})` : ""}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeGame === "adoptme"}
          className={`game-tab-btn ${activeGame === "adoptme" ? "active-adoptme" : ""}`}
          onClick={() => switchGame("adoptme")}
        >
          🐾 Adopt Me {extFeed.adoptme.length > 0 ? `(${extFeed.adoptme.length})` : ""}
        </button>
      </div>

      {activeGame !== "bfv" ? (
        <ExternalGameValuesView lang={lang} gameId={activeGame} feed={extFeed} />
      ) : (
      <>
      <section className="card">
        <h4 style={{ margin: "0 0 8px 0" }} className="green">
          {t(lang, "risingStripTitle")}
        </h4>
        <div className="marquee-viewport">
          <div className={`marquee-track ${lang === "ar" ? "dir-ar" : ""}`}>
            {(risingStrip.length > 0 ? [...risingStrip, ...risingStrip] : []).map((it, idx) => {
              const cv = resolveItemCashValuation(it, "physical", kitsuneBfv, anchorEgp, usdtEgp);
              return (
                <div
                  key={`r-${it.slug}-${idx}`}
                  className="h-scroll-card rising"
                  onClick={() => onChangeSearchQuery(it.name)}
                >
                  <div className="controls-row" style={{ gap: 6, flexWrap: "nowrap", marginBottom: 4 }}>
                    <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={26} />
                    <strong style={{ fontSize: "0.9rem" }}>{it.name}</strong>
                  </div>
                  <div className="gold" style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                    {formatValue(it.physical_value)} • {cv.fairEgp.toFixed(0)} EGP
                  </div>
                  <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 4 }}>
                    <span className="muted">D{it.demand}/10</span>
                    <span className="badge badge-hot">{it.trend}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <h4 style={{ margin: "12px 0 8px 0" }} className="amber">
          {t(lang, "otherStripTitle")}
        </h4>
        <div className="marquee-viewport">
          <div className={`marquee-track slow ${lang === "ar" ? "dir-ar" : ""}`}>
            {(droppingStrip.length > 0 ? [...droppingStrip, ...droppingStrip] : []).map((it, idx) => {
              const cv = resolveItemCashValuation(it, "physical", kitsuneBfv, anchorEgp, usdtEgp);
              return (
                <div
                  key={`d-${it.slug}-${idx}`}
                  className="h-scroll-card dropping"
                  onClick={() => onChangeSearchQuery(it.name)}
                >
                  <div className="controls-row" style={{ gap: 6, flexWrap: "nowrap", marginBottom: 4 }}>
                    <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={26} />
                    <strong style={{ fontSize: "0.9rem" }}>{it.name}</strong>
                  </div>
                  <div className="gold" style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                    {formatValue(it.physical_value)} • {cv.fairEgp.toFixed(0)} EGP
                  </div>
                  <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 4 }}>
                    <span className="muted">D{it.demand}/10</span>
                    <span className={`badge ${trendColorClass(it.trend)}`}>{it.trend || "Stable"}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {listings.length > 0 && (
        <section className="card">
          <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
            <h4 style={{ margin: 0 }} className="gold">
              {t(lang, "memberOffersTitle")}
            </h4>
            <button type="button" className="btn" onClick={() => onNavigate("/trades")}>
              {t(lang, "tabSellers")} →
            </button>
          </div>
          <div className="h-scroll-strip">
            {listings.slice(0, 12).map((l) => {
              const seller = profiles[l.seller_id];
              return (
                <div key={l.id} className="h-scroll-card" style={{ minWidth: 230 }}>
                  <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                    <strong>
                      <StyledUserName name={seller?.display_name || "Trader"} profile={seller} lang={lang} />
                    </strong>
                    <span className="badge badge-neutral">{l.listing_type}</span>
                  </div>
                  <div className="green" style={{ fontSize: "0.85rem" }}>
                    {(l.offering_json ?? []).map((x) => x.name).join(" + ")} ({formatValue(l.offering_bfv)})
                  </div>
                  <div className="amber" style={{ fontSize: "0.85rem" }}>
                    {l.listing_type === "cash_sell"
                      ? `${l.cash_price_egp ?? "—"} EGP`
                      : `${(l.wanting_json ?? []).map((x) => x.name).join(" + ") || "Open"} (${formatValue(l.wanting_bfv)})`}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <div className="controls-row" style={{ gap: 6 }}>
            {CATEGORY_TABS.map((cat) => (
              <button
                key={cat}
                type="button"
                className={`chip-btn ${catFilter === cat ? "active" : ""}`}
                onClick={() => setCatFilter(cat)}
              >
                {cat === "ALL" ? t(lang, "allCategories") : cat}
              </button>
            ))}
          </div>

          <div className="segmented-toggle">
            <button
              type="button"
              className={`seg-btn ${priceMode === "physical" ? "active" : ""}`}
              onClick={() => onChangePriceMode("physical")}
            >
              {t(lang, "modePhysical")}
            </button>
            <button
              type="button"
              className={`seg-btn ${priceMode === "perm" ? "active" : ""}`}
              onClick={() => onChangePriceMode("perm")}
            >
              {t(lang, "modePerm")}
            </button>
          </div>
        </div>

        <div className="controls-row" style={{ marginBottom: 10 }}>
          <input
            className="input"
            style={{ flex: 1, minWidth: 230 }}
            placeholder={t(lang, "searchFruitPh")}
            value={searchQuery}
            onChange={(e) => onChangeSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="btn"
              onClick={() => onChangeSearchQuery("")}
            >
              ✕
            </button>
          )}
          <select
            aria-label={t(lang, "sortLabel")}
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as SortKey)}
          >
            <option value="val_desc">{t(lang, "sortValDesc")}</option>
            <option value="val_asc">{t(lang, "sortValAsc")}</option>
            <option value="demand_desc">{t(lang, "sortDemandDesc")}</option>
            <option value="change_7d">{t(lang, "sortChange7d")}</option>
            <option value="name_asc">{t(lang, "sortNameAsc")}</option>
          </select>
        </div>

        <div className="controls-row" style={{ gap: 6, marginBottom: 12 }}>
          <span className="muted">{t(lang, "trendFilterLabel")}:</span>
          {TREND_CHIPS.map((tr) => (
            <button
              key={tr}
              type="button"
              className={`chip-btn small ${trendFilter === tr ? "active" : ""}`}
              onClick={() => setTrendFilter(tr)}
            >
              {tr === "ALL" ? t(lang, "filterAll") : tr}
            </button>
          ))}
          <span className="muted" style={{ marginInlineStart: "auto" }}>
            {filteredCatalog.length} {t(lang, "itemsCountLabel")}
          </span>
        </div>

        <div className="vl-grid">
          {filteredCatalog.map((it) => {
            const val = itemValueForMode(it, priceMode);
            const cv = resolveItemCashValuation(it, priceMode, kitsuneBfv, anchorEgp, usdtEgp);
            const holders = fruitHolderStats.get(it.slug);
            const demandVal =
              priceMode === "perm" && (it.perm_demand ?? 0) > 0
                ? it.perm_demand ?? 0
                : it.demand;
            const prev7d = it.value_7d_ago ?? 0;
            const has7d = priceMode === "physical" && prev7d > 0 && it.physical_value > 0;
            const delta7d = has7d ? it.physical_value - prev7d : 0;
            const pct7d = has7d ? (delta7d / prev7d) * 100 : 0;
            const hasRange = (it.value_min ?? 0) > 0 && (it.value_max ?? 0) > 0;

            return (
              <article key={it.slug} className="vl-card">
                <div className="vl-card-head">
                  <div className="controls-row" style={{ gap: 9, flexWrap: "nowrap", minWidth: 0 }}>
                    <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={38} />
                    <div style={{ minWidth: 0 }}>
                      <div className="vl-item-name" title={it.name}>
                        {it.name}
                      </div>
                      {it.arabic_name && (
                        <div className="muted" style={{ fontSize: "0.78rem" }}>
                          {it.arabic_name}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="controls-row" style={{ gap: 4, flexShrink: 0 }}>
                    {it.rarity && <span className="badge badge-neutral">{it.rarity}</span>}
                    <span className="badge badge-gold">{it.category}</span>
                  </div>
                </div>

                <div className="vl-price-row">
                  <div>
                    <div className="vl-main-val gold">
                      {val > 0
                        ? formatValue(val)
                        : it.valuation_status === "offer_only"
                        ? "O/C"
                        : "—"}
                    </div>
                    {hasRange && (
                      <div className="muted" style={{ fontSize: "0.74rem" }}>
                        {t(lang, "rangeLabel")}: {formatValue(it.value_min || 0)} –{" "}
                        {formatValue(it.value_max || 0)}
                      </div>
                    )}
                  </div>
                  <div style={{ textAlign: "end" }} title={cv.isCustom ? (lang === "ar" ? "سعر مخصص محدد بواسطة الإدارة" : "Custom admin/mod cash price") : undefined}>
                    <div style={{ fontSize: "0.86rem", fontWeight: 700 }} className={cv.isCustomEgp ? "green" : undefined}>
                      {cv.fairEgp > 0
                        ? `${cv.fairEgp.toFixed(1)} EGP`
                        : "—"}
                    </div>
                    <div className="muted" style={{ fontSize: "0.76rem", color: cv.isCustomUsdt ? "#ffd666" : undefined }}>
                      {cv.fairUsdt > 0 ? `$${cv.fairUsdt.toFixed(2)} USDT` : ""}
                    </div>
                  </div>
                </div>

                <div className="vl-meta-row">
                  <span className={`badge ${trendColorClass(it.trend)}`}>
                    {it.trend || "Stable"}
                  </span>
                  {has7d && (
                    <span
                      className={`badge ${
                        delta7d > 0
                          ? "badge-hot"
                          : delta7d < 0
                          ? "badge-warn"
                          : "badge-neutral"
                      }`}
                    >
                      7D: {delta7d > 0 ? "+" : ""}
                      {formatValue(Math.abs(delta7d))} ({pct7d >= 0 ? "+" : ""}
                      {pct7d.toFixed(1)}%)
                    </span>
                  )}
                  {holders && (
                    <span className="badge badge-neutral">
                      🎒 {holders.totalUnits} ({holders.owners})
                    </span>
                  )}
                </div>

                <div className="vl-demand-wrap">
                  <div className="controls-row" style={{ justifyContent: "space-between", fontSize: "0.78rem" }}>
                    <span className="muted">{t(lang, "colDemand")}</span>
                    <strong>{demandVal}/10</strong>
                  </div>
                  <div className="vl-demand-track">
                    <div
                      className="vl-demand-fill"
                      style={{ width: `${Math.min(100, Math.max(0, demandVal * 10))}%` }}
                    />
                  </div>
                </div>

                <div className="vl-substats muted">
                  {it.beli_price > 0 && <span>Beli: {formatValue(it.beli_price)}</span>}
                  {(it.robux_price ?? 0) > 0 && (
                    <span>Robux: {it.robux_price?.toLocaleString()}</span>
                  )}
                </div>

                <div className="vl-actions">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => onNavigate("/calculator", { add: it.slug })}
                  >
                    ⚖️ {t(lang, "compareCalcBtn")}
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => onFindInTrades(it)}
                  >
                    🔍 {t(lang, "findInTradesBtn")}
                  </button>
                </div>
              </article>
            );
          })}
        </div>

        {filteredCatalog.length === 0 && (
          <div className="muted" style={{ textAlign: "center", padding: 24 }}>
            {t(lang, "noMatchingItems")}
          </div>
        )}
      </section>
      </>
      )}
    </>
  );
}
