import { useEffect, useMemo, useState } from "react";
import {
  CompactGameItem,
  ExternalGameId,
  formatExternalValue,
  MultiGamePricesState,
  parseDemandScore,
} from "../hooks/useMultiGamePrices";
import { trendColorClass } from "../lib/bfvMath";
import { Lang } from "../lib/types";

type ExtSortKey = "val_desc" | "val_asc" | "demand_desc" | "name_asc";

const ADOPT_VARIANTS = ["FR", "NFR", "MFR", "N", "M", "NR", "NF", "MR", "MF", "NP", "R", "F"] as const;

const SITE_PUBLIC_BASE = "https://goky40.github.io/bfv/";

function resolveIconSrc(rawUrl?: string): string {
  const u = (rawUrl || "").trim();
  if (!u.startsWith("https://")) return "";
  if (u.startsWith(SITE_PUBLIC_BASE)) {
    return `./${u.slice(SITE_PUBLIC_BASE.length)}`;
  }
  return u;
}

function ExternalItemIcon({ item }: { item: CompactGameItem }) {
  const [failed, setFailed] = useState(false);
  const src = resolveIconSrc(item.img);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  const initials = (item.n || item.s || "?").trim().slice(0, 2).toUpperCase();
  if (!src || failed) {
    return (
      <span className="ext-icon-fallback" title={item.n} aria-label={item.n}>
        {initials}
      </span>
    );
  }
  return (
    <img
      src={src}
      alt={item.n}
      width={40}
      height={40}
      loading="lazy"
      decoding="async"
      className="ext-icon-img"
      onError={() => setFailed(true)}
    />
  );
}

function itemDisplayVal(item: CompactGameItem, gameId: ExternalGameId, variant: string): number {
  if (gameId === "adoptme" && item.vs) {
    const v = item.vs[variant];
    if (typeof v === "number" && v > 0) return v;
  }
  return Number(item.v || 0);
}

function formatUpdatedAt(raw: string, lang: Lang): string {
  if (!raw) return lang === "ar" ? "غير معروف" : "Unknown";
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return raw;
  return dt.toLocaleString(lang === "ar" ? "ar-EG" : "en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ExternalGameValuesView({
  lang,
  gameId,
  feed,
}: {
  lang: Lang;
  gameId: ExternalGameId;
  feed: MultiGamePricesState;
}) {
  const [query, setQuery] = useState("");
  const [rarityFilter, setRarityFilter] = useState("ALL");
  const [trendFilter, setTrendFilter] = useState("ALL");
  const [sortBy, setSortBy] = useState<ExtSortKey>("val_desc");
  const [variant, setVariant] = useState<string>("FR");

  const rawItems = gameId === "mm2" ? feed.mm2 : feed.adoptme;
  const isAr = lang === "ar";
  const gameTitle = gameId === "mm2" ? "Murder Mystery 2 (MM2)" : "Adopt Me!";
  const defaultSource =
    gameId === "mm2"
      ? "https://gameful.com/murder-mystery-2/value-list"
      : "https://adoptmevalues.gg/value-list";
  const sourceUrl = feed.sources[gameId] || defaultSource;
  const sourceLabel = gameId === "mm2" ? "gameful.com" : "adoptmevalues.gg";

  useEffect(() => {
    setQuery("");
    setRarityFilter("ALL");
    setTrendFilter("ALL");
  }, [gameId]);

  const rarities = useMemo(() => {
    const set = new Set<string>();
    for (const it of rawItems) {
      if (it.r) set.add(it.r);
    }
    return ["ALL", ...Array.from(set).sort((a, b) => a.localeCompare(b))];
  }, [rawItems]);

  const trends = useMemo(() => {
    const set = new Set<string>();
    for (const it of rawItems) {
      if (it.t) set.add(it.t);
    }
    return ["ALL", ...Array.from(set).sort((a, b) => a.localeCompare(b))];
  }, [rawItems]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = rawItems.filter((it) => {
      if (rarityFilter !== "ALL" && it.r !== rarityFilter) return false;
      if (trendFilter !== "ALL" && (it.t || "Stable") !== trendFilter) return false;
      if (!q) return true;
      return it.n.toLowerCase().includes(q) || it.s.toLowerCase().includes(q);
    });
    const sorted = [...list];
    sorted.sort((a, b) => {
      const va = itemDisplayVal(a, gameId, variant);
      const vb = itemDisplayVal(b, gameId, variant);
      if (sortBy === "val_desc") return vb - va || a.n.localeCompare(b.n);
      if (sortBy === "val_asc") return va - vb || a.n.localeCompare(b.n);
      if (sortBy === "demand_desc") {
        return parseDemandScore(b.d) - parseDemandScore(a.d) || vb - va;
      }
      return a.n.localeCompare(b.n);
    });
    return sorted;
  }, [rawItems, query, rarityFilter, trendFilter, sortBy, gameId, variant]);

  const feedLabel =
    feed.sourceKind === "site"
      ? isAr
        ? "ملف الموقع (prices.json)"
        : "Site feed (prices.json)"
      : feed.sourceKind === "supabase"
      ? isAr
        ? "نسخة احتياطية (Supabase)"
        : "Backup (Supabase)"
      : "—";

  return (
    <section className="card">
      <div className={`ext-price-banner ${gameId}`}>
        <div>
          <h3 className="ext-banner-title">
            {gameId === "mm2" ? "🔪" : "🐾"} {gameTitle}{" "}
            {isAr ? "— الأسعار الحية" : "— Live Value List"}
          </h3>
          <div className="muted ext-banner-meta">
            {isAr ? "المصدر المباشر:" : "Direct source:"}{" "}
            <a href={sourceUrl} target="_blank" rel="noopener noreferrer" className="ext-source-link">
              {sourceLabel}
            </a>{" "}
            • {isAr ? "آخر تحديث:" : "Updated:"} {formatUpdatedAt(feed.updatedAt, lang)} •{" "}
            {feedLabel}
          </div>
          <div className="muted ext-banner-note">
            {isAr
              ? "نفس هذا الملف (data/prices.json) يقرأه تطبيق الأندرويد ويحفظه محلياً بدون استهلاك إنترنت متكرر."
              : "Android app syncs and caches this exact same data/prices.json feed locally."}
          </div>
        </div>
        <button type="button" className="btn" onClick={feed.refresh} disabled={feed.loading}>
          {feed.loading ? (isAr ? "جاري التحديث..." : "Refreshing...") : isAr ? "↻ تحديث الأسعار" : "↻ Refresh"}
        </button>
      </div>

      {gameId === "adoptme" && (
        <div className="ext-variant-row">
          <span className="muted">{isAr ? "النوع (Variant):" : "Variant:"}</span>
          {ADOPT_VARIANTS.map((v) => (
            <button
              key={v}
              type="button"
              className={`chip-btn small ${variant === v ? "active" : ""}`}
              onClick={() => setVariant(v)}
            >
              {v}
            </button>
          ))}
        </div>
      )}

      <div className="controls-row" style={{ marginBottom: 10 }}>
        <input
          className="input"
          style={{ flex: 1, minWidth: 220 }}
          placeholder={
            gameId === "mm2"
              ? isAr
                ? "ابحث عن سلاح MM2..."
                : "Search MM2 weapon..."
              : isAr
              ? "ابحث عن حيوان Adopt Me..."
              : "Search Adopt Me pet..."
          }
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {query && (
          <button type="button" className="btn" onClick={() => setQuery("")}>
            ✕
          </button>
        )}
        <select
          aria-label={isAr ? "الترتيب" : "Sort"}
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as ExtSortKey)}
        >
          <option value="val_desc">{isAr ? "الأعلى قيمة" : "Value: High → Low"}</option>
          <option value="val_asc">{isAr ? "الأقل قيمة" : "Value: Low → High"}</option>
          <option value="demand_desc">{isAr ? "الأعلى طلباً" : "Demand: High → Low"}</option>
          <option value="name_asc">{isAr ? "الاسم أ–ي" : "Name: A → Z"}</option>
        </select>
        {trends.length > 2 && (
          <select
            aria-label={isAr ? "الاتجاه" : "Trend"}
            value={trendFilter}
            onChange={(e) => setTrendFilter(e.target.value)}
          >
            {trends.map((tr) => (
              <option key={tr} value={tr}>
                {tr === "ALL" ? (isAr ? "كل الاتجاهات" : "All trends") : tr}
              </option>
            ))}
          </select>
        )}
      </div>

      <div className="controls-row" style={{ gap: 6, marginBottom: 12 }}>
        {rarities.map((rar) => (
          <button
            key={rar}
            type="button"
            className={`chip-btn small ${rarityFilter === rar ? "active" : ""}`}
            onClick={() => setRarityFilter(rar)}
          >
            {rar === "ALL" ? (isAr ? "كل الندرات" : "All rarities") : rar}
          </button>
        ))}
        <span className="muted" style={{ marginInlineStart: "auto" }}>
          {filtered.length} {isAr ? "عنصر" : "items"}
        </span>
      </div>

      {feed.loading && rawItems.length === 0 && (
        <div className="muted ext-empty-state">
          {isAr ? "جاري تحميل الأسعار..." : "Loading live prices..."}
        </div>
      )}

      {feed.error && rawItems.length === 0 && (
        <div className="ext-empty-state" style={{ color: "var(--red)" }}>
          {isAr ? "تعذّر تحميل الأسعار:" : "Failed to load prices:"} {feed.error}
        </div>
      )}

      {rawItems.length > 0 && (
        <div className="vl-grid">
          {filtered.map((it) => {
            const val = itemDisplayVal(it, gameId, variant);
            const demandScore = parseDemandScore(it.d);
            const hasRange = gameId === "mm2" && (it.lo ?? 0) > 0 && (it.hi ?? 0) > 0;
            const usingFallbackVariant =
              gameId === "adoptme" && (!it.vs || !(variant in it.vs));
            return (
              <article key={it.s} className={`vl-card ext-card-${gameId}`}>
                <div className="vl-card-head">
                  <div className="controls-row" style={{ gap: 9, flexWrap: "nowrap", minWidth: 0 }}>
                    <ExternalItemIcon item={it} />
                    <div style={{ minWidth: 0 }}>
                      <div className="vl-item-name" title={it.n}>
                        {it.n}
                      </div>
                      <div className="muted" style={{ fontSize: "0.75rem" }}>
                        {it.c || (gameId === "mm2" ? "Weapon" : "Pet")}
                      </div>
                    </div>
                  </div>
                  <div className="controls-row" style={{ gap: 4, flexShrink: 0 }}>
                    {it.r && <span className="badge badge-neutral">{it.r}</span>}
                  </div>
                </div>

                <div className="vl-price-row">
                  <div>
                    <div className={`vl-main-val ${gameId === "mm2" ? "ext-mm2-val" : "ext-adopt-val"}`}>
                      {formatExternalValue(val, gameId)}
                    </div>
                    {hasRange && (
                      <div className="muted" style={{ fontSize: "0.74rem" }}>
                        {isAr ? "النطاق:" : "Range:"}{" "}
                        {formatExternalValue(it.lo || 0, "mm2")} –{" "}
                        {formatExternalValue(it.hi || 0, "mm2")}
                      </div>
                    )}
                    {gameId === "adoptme" && (
                      <div className="muted" style={{ fontSize: "0.73rem" }}>
                        {usingFallbackVariant
                          ? isAr
                            ? "القيمة الأساسية (FR)"
                            : "Base value (FR)"
                          : variant}
                      </div>
                    )}
                  </div>
                  <span className={`badge ${trendColorClass(it.t)}`}>{it.t || "Stable"}</span>
                </div>

                {gameId === "adoptme" && it.vs && (
                  <div className="ext-variant-mini">
                    {(["FR", "NFR", "MFR"] as const)
                      .filter((k) => (it.vs?.[k] ?? 0) > 0)
                      .map((k) => (
                        <span
                          key={k}
                          className={`ext-mini-pill ${variant === k ? "selected" : ""}`}
                        >
                          {k}: {formatExternalValue(it.vs?.[k] ?? 0, "adoptme")}
                        </span>
                      ))}
                  </div>
                )}

                {it.d && (
                  <div className="vl-demand-wrap">
                    <div className="controls-row" style={{ justifyContent: "space-between", fontSize: "0.78rem" }}>
                      <span className="muted">{isAr ? "الطلب" : "Demand"}</span>
                      <strong>{it.d}</strong>
                    </div>
                    <div className="vl-demand-track">
                      <div
                        className="vl-demand-fill"
                        style={{ width: `${Math.min(100, demandScore * 10)}%` }}
                      />
                    </div>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}

      {!feed.loading && rawItems.length > 0 && filtered.length === 0 && (
        <div className="muted ext-empty-state">
          {isAr ? "لا توجد عناصر مطابقة للبحث." : "No matching items found."}
        </div>
      )}
    </section>
  );
}
