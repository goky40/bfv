import { FruitIcon, StyledUserName } from "./FruitIcon";
import { TabId } from "../hooks/useHashRoute";
import {
  CalcSlotItem,
  computeBagCashTotals,
  evaluateListingForMyBag,
  evaluateTradeWFL,
  formatValue,
  isSpecialCatalogItem,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { getTradeIntent, intentLabel, isIntentSlug } from "../lib/tradeIntents";
import {
  BagEntry,
  CatalogItem,
  Lang,
  MarketListingRow,
  ProfileRow,
  ScammerBlacklistRow,
} from "../lib/types";

function formatRelativeTime(iso: string): string {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

function toCalcSlots(entries: BagEntry[], fallbackMode: "physical" | "perm", catalogMap: Map<string, CatalogItem>): CalcSlotItem[] {
  const out: CalcSlotItem[] = [];
  for (const e of entries) {
    if (isIntentSlug(e.slug)) continue;
    const cat = catalogMap.get(e.slug);
    const special = cat ? isSpecialCatalogItem(cat) : false;
    const m: "physical" | "perm" =
      special ? "physical" : e.mode === "perm" || fallbackMode === "perm" ? "perm" : "physical";
    for (let i = 0; i < Math.max(1, e.qty || 1); i++) {
      out.push({ slug: e.slug, mode: m, qty: 1 });
      if (out.length >= 4) return out;
    }
  }
  return out;
}

export function TradeListingCard({
  lang,
  listing,
  seller,
  catalogMap,
  blacklist,
  currentUserId,
  hasMyBag,
  myBagCounts,
  isSaved,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  onMakeOffer,
  onToggleSave,
  onOpenDm,
  onNavigate,
  onViewOffers,
  onCompleteListing,
  onCancelListing,
  onReportSeller,
}: {
  lang: Lang;
  listing: MarketListingRow;
  seller: ProfileRow | undefined;
  catalogMap: Map<string, CatalogItem>;
  blacklist: ScammerBlacklistRow[];
  currentUserId: string | null;
  hasMyBag: boolean;
  myBagCounts: Map<string, number>;
  isSaved: boolean;
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  onMakeOffer: (listing: MarketListingRow) => void;
  onToggleSave: (listingId: number) => void;
  onOpenDm: (sellerId: string) => void;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
  onViewOffers: (listing: MarketListingRow) => void;
  onCompleteListing: (listingId: number) => void;
  onCancelListing: (listingId: number) => void;
  onReportSeller: (sellerId: string) => void;
}) {
  const isOwner = Boolean(currentUserId && currentUserId === listing.seller_id);
  const offersCount = listing.offers_count ?? 0;

  const isBlacklisted = blacklist.some(
    (b) =>
      (seller?.roblox_user_id && b.roblox_user_id === seller.roblox_user_id) ||
      (seller?.roblox_username &&
        b.roblox_username.toLowerCase() === seller.roblox_username.toLowerCase())
  );
  const isFlagged =
    isBlacklisted ||
    seller?.seller_tier === "flagged" ||
    seller?.is_banned;

  const offeringSlots = toCalcSlots(listing.offering_json ?? [], listing.mode, catalogMap);
  const wantingSlots = toCalcSlots(listing.wanting_json ?? [], listing.mode, catalogMap);
  const wantingFruitCount = (listing.wanting_json ?? []).filter(
    (x) => !isIntentSlug(x.slug)
  ).length;

  // Taker perspective: taker gives `wanting`, gets `offering`
  const wfl =
    listing.listing_type === "trade" && wantingFruitCount > 0
      ? evaluateTradeWFL(
          wantingSlots,
          offeringSlots,
          catalogMap,
          kitsuneBfv,
          anchorEgp,
          usdtEgp
        )
      : null;

  const offerCash = computeBagCashTotals(
    listing.offering_json ?? [],
    catalogMap,
    kitsuneBfv,
    anchorEgp,
    usdtEgp,
    listing.mode === "perm" ? "perm" : "physical"
  );

  const bagMatch =
    hasMyBag && listing.listing_type === "trade" && !isOwner
      ? evaluateListingForMyBag(listing, myBagCounts)
      : null;

  function openInCalculator() {
    const g = wantingSlots
      .map((s) => `${s.slug}:${s.mode === "perm" ? "m" : "p"}`)
      .join(",");
    const tParam = offeringSlots
      .map((s) => `${s.slug}:${s.mode === "perm" ? "m" : "p"}`)
      .join(",");
    onNavigate("/calculator", { g, t: tParam });
  }

  const avatarLetter = (seller?.display_name || "T").slice(0, 1).toUpperCase();

  return (
    <article className={`trade-pro-card ${isFlagged ? "flagged" : ""}`}>
      {isFlagged && (
        <div className="trade-scam-banner">
          🚨 {t(lang, "tradeScamWarning")}
        </div>
      )}

      <div className="trade-card-head">
        <div className="controls-row" style={{ gap: 9, flexWrap: "nowrap", minWidth: 0 }}>
          {seller?.avatar_url ? (
            <img
              src={seller.avatar_url}
              alt={seller.display_name}
              className="trade-avatar"
            />
          ) : (
            <div className="trade-avatar fallback">{avatarLetter}</div>
          )}
          <div style={{ minWidth: 0 }}>
            <div className="controls-row" style={{ gap: 5, flexWrap: "nowrap" }}>
              <strong className="vl-item-name" style={{ fontSize: "0.94rem" }}>
                <StyledUserName name={seller?.display_name || "Trader"} profile={seller} lang={lang} />
              </strong>
            </div>
            <div className="muted" style={{ fontSize: "0.74rem" }}>
              {formatRelativeTime(listing.created_at)} •{" "}
              <span className="badge badge-neutral" style={{ fontSize: "0.68rem", padding: "1px 6px" }}>
                {listing.listing_type === "cash_sell"
                  ? t(lang, "typeCashSell")
                  : listing.listing_type === "cash_buy"
                  ? t(lang, "typeCashBuy")
                  : t(lang, "typeTrade")}
              </span>
            </div>
          </div>
        </div>

        <div className="controls-row" style={{ gap: 4, justifyContent: "flex-end" }}>
          {listing.bag_verified && (
            <span className="badge badge-hot">🛡️ {t(lang, "bagVerifiedBadge")}</span>
          )}
          {seller?.roblox_verified && (
            <span className="badge badge-gold">
              🎮 {seller.roblox_username}
            </span>
          )}
          <span className="badge badge-neutral">
            Trust {seller?.trust_score ?? 100}%
          </span>
        </div>
      </div>

      <div className="trade-sides-grid">
        <div className="trade-side-box">
          <div className="muted" style={{ fontSize: "0.74rem", marginBottom: 5 }}>
            🟢 {t(lang, "offeringLabel")} ({formatValue(listing.offering_bfv)})
          </div>
          <div className="controls-row" style={{ gap: 5 }}>
            {(listing.offering_json ?? []).map((x, idx) => {
              const cat = catalogMap.get(x.slug);
              const isPerm =
                x.mode === "perm" ||
                (listing.mode === "perm" && cat && !isSpecialCatalogItem(cat));
              return (
                <span key={`off-${x.slug}-${idx}`} className="trade-chip">
                  <FruitIcon
                    slug={x.slug}
                    name={cat?.name || x.name}
                    iconUrl={cat?.icon_url}
                    size={20}
                  />
                  <span>
                    {x.qty > 1 ? `${x.qty}× ` : ""}
                    {lang === "ar" && cat?.arabic_name ? cat.arabic_name : x.name}
                  </span>
                  <span className={`badge ${isPerm ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.64rem", padding: "0 5px" }}>
                    {isPerm ? "Perm" : "Phys"}
                  </span>
                </span>
              );
            })}
          </div>
        </div>

        <div className="trade-side-box">
          <div className="muted" style={{ fontSize: "0.74rem", marginBottom: 5 }}>
            🟡 {t(lang, "lookingForLabel")}{" "}
            {listing.listing_type === "trade" &&
            (listing.wanting_bfv > 0 || wantingFruitCount > 0)
              ? `(${formatValue(listing.wanting_bfv)})`
              : ""}
          </div>
          {listing.listing_type !== "trade" ? (
            <div className="gold" style={{ fontWeight: 800, fontSize: "0.95rem" }}>
              💵 {listing.cash_price_egp ?? "—"} EGP ($
              {listing.cash_price_usdt ?? "—"})
            </div>
          ) : (listing.wanting_json?.length ?? 0) === 0 ? (
            <span className="badge badge-gold">{t(lang, "openToOffersPill")}</span>
          ) : (
            <div className="controls-row" style={{ gap: 6, alignItems: "center" }}>
              {(listing.wanting_json ?? []).map((x, idx) => {
                const intent = getTradeIntent(x.slug);
                if (intent) {
                  return (
                    <div
                      key={`wnt-${x.slug}-${idx}`}
                      className={`intent-token-badge ${intent.toneClass}`}
                    >
                      <span className="intent-circle">{intent.icon}</span>
                      <span className="intent-label">{intentLabel(intent, lang)}</span>
                    </div>
                  );
                }
                const cat = catalogMap.get(x.slug);
                const isPerm =
                  x.mode === "perm" ||
                  (listing.mode === "perm" && cat && !isSpecialCatalogItem(cat));
                return (
                  <span key={`wnt-${x.slug}-${idx}`} className="trade-chip">
                    <FruitIcon
                      slug={x.slug}
                      name={cat?.name || x.name}
                      iconUrl={cat?.icon_url}
                      size={20}
                    />
                    <span>
                      {x.qty > 1 ? `${x.qty}× ` : ""}
                      {lang === "ar" && cat?.arabic_name ? cat.arabic_name : x.name}
                    </span>
                    <span className={`badge ${isPerm ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.64rem", padding: "0 5px" }}>
                      {isPerm ? "Perm" : "Phys"}
                    </span>
                  </span>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {(listing.open_to_offers || (listing.not_looking_for?.length ?? 0) > 0) && (
        <div className="controls-row" style={{ gap: 6 }}>
          {listing.open_to_offers && (
            <span className="badge badge-hot">✨ {t(lang, "openToOffersPill")}</span>
          )}
          {(listing.not_looking_for?.length ?? 0) > 0 && (
            <span className="badge badge-warn">
              🚫 {t(lang, "notLookingForLabel")}:{" "}
              {listing.not_looking_for!
                .map((s) => catalogMap.get(s)?.name || s)
                .join(", ")}
            </span>
          )}
        </div>
      )}

      <div className="trade-analysis-strip">
        <span className={`badge ${listing.beli_ok ? "badge-hot" : "badge-warn"}`}>
          {listing.beli_ok ? t(lang, "beliOk") : t(lang, "beliLock")}
        </span>
        {wfl && (
          <span
            className={`badge ${
              wfl.diffPct > 5
                ? "badge-hot"
                : wfl.diffPct >= -5
                ? "badge-neutral"
                : "badge-warn"
            }`}
          >
            {wfl.verdict.replace("_", " ")} ({wfl.diffPct >= 0 ? "+" : ""}
            {wfl.diffPct.toFixed(0)}%)
          </span>
        )}
        {offerCash.fairEgp > 0 && (
          <span className="muted" style={{ fontSize: "0.78rem" }}>
            💵 {offerCash.fairEgp.toFixed(0)} EGP (${offerCash.fairUsdt.toFixed(2)})
          </span>
        )}
        {bagMatch &&
          (bagMatch.status === "CAN_DO_NOW" ||
            bagMatch.status === "NEAR_MATCH" ||
            bagMatch.missingNames.length > 0) && (
            <span
              className={`badge ${
                bagMatch.status === "CAN_DO_NOW"
                  ? "badge-hot"
                  : bagMatch.status === "NEAR_MATCH"
                  ? "badge-amber"
                  : "badge-neutral"
              }`}
            >
              {bagMatch.status === "CAN_DO_NOW"
                ? t(lang, "canDoNow")
                : bagMatch.status === "NEAR_MATCH"
                ? `${t(lang, "nearMatch")}: ${bagMatch.missingNames.join(", ")}`
                : `${t(lang, "missingItemsLabel")}: ${bagMatch.missingNames.slice(0, 2).join(", ")}`}
            </span>
          )}
      </div>

      {listing.notes && (
        <div className="trade-notes-line">💬 {listing.notes}</div>
      )}

      <div className="trade-card-footer">
        <button
          type="button"
          className="btn btn-primary"
          disabled={isOwner}
          onClick={() => onMakeOffer(listing)}
        >
          🤝 {t(lang, "makeOfferBtn")}
          {offersCount > 0 ? ` (${offersCount})` : ""}
        </button>

        <button
          type="button"
          className={`btn ${isSaved ? "btn-green" : ""}`}
          onClick={() => onToggleSave(listing.id)}
        >
          {isSaved ? `★ ${t(lang, "savedBtn")}` : `☆ ${t(lang, "saveBtn")}`}
        </button>

        {!isOwner && (
          <button
            type="button"
            className="btn"
            onClick={() => onOpenDm(listing.seller_id)}
          >
            💬 {t(lang, "messageSellerBtn")}
          </button>
        )}

        <button
          type="button"
          className="btn"
          onClick={openInCalculator}
        >
          ⚖️ {t(lang, "openInCalcBtn")}
        </button>

        {isOwner ? (
          <>
            <button
              type="button"
              className="btn"
              onClick={() => onViewOffers(listing)}
            >
              📥 {t(lang, "viewOffersBtn")} ({offersCount})
            </button>
            <button
              type="button"
              className="btn btn-green"
              onClick={() => onCompleteListing(listing.id)}
            >
              {t(lang, "markDoneBtn")}
            </button>
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => onCancelListing(listing.id)}
            >
              {t(lang, "cancelListingBtn")}
            </button>
          </>
        ) : (
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => onReportSeller(listing.seller_id)}
          >
            {t(lang, "reportBtn")}
          </button>
        )}
      </div>
    </article>
  );
}
