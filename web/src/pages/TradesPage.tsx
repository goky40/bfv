import { FormEvent, useEffect, useMemo, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { FruitIcon, StyledUserName } from "../components/FruitIcon";
import { ItemPickerModal } from "../components/ItemPickerModal";
import { MakeOfferModal } from "../components/MakeOfferModal";
import { RateTraderModal } from "../components/RateTraderModal";
import { TradeListingCard } from "../components/TradeListingCard";
import { buildHashUrl, TabId } from "../hooks/useHashRoute";
import { useTradesHub, verifyOfferingAgainstBag } from "../hooks/useTradesHub";
import { validateUserTextForScamLinks } from "../lib/antiScam";
import {
  CalcSlotItem,
  computeBagCashTotals,
  computeMixedBeliCheckAndFiller,
  evaluateListingForMyBag,
  formatValue,
  isSpecialCatalogItem,
  itemValueForMode,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { supabase } from "../lib/supabase";
import {
  TRADE_INTENTS,
  TradeIntentKey,
  getTradeIntent,
  intentLabel,
  intentToBagEntry,
  isIntentSlug,
} from "../lib/tradeIntents";
import {
  BagEntry,
  BagSnapshotRow,
  CatalogItem,
  Lang,
  MarketListingRow,
  ProfileRow,
  ScammerBlacklistRow,
} from "../lib/types";

type TradesSubTab = "all" | "for_you" | "saved" | "my_trades" | "verified_sellers";
type TradesSort = "newest" | "highest_val" | "best_profit";

function parseDraftSlots(
  raw: string | null,
  catalogMap: Map<string, CatalogItem>
): BagEntry[] {
  if (!raw) return [];
  const out: BagEntry[] = [];
  for (const part of raw.split(",")) {
    const trimmed = part.trim().toLowerCase();
    if (!trimmed) continue;
    const [slugPart, modePart] = trimmed.split(":");
    const slug = (slugPart || "").trim();
    const cat = catalogMap.get(slug);
    if (!cat) continue;
    const mode: "physical" | "perm" =
      modePart === "m" && !isSpecialCatalogItem(cat) && cat.perm_value > 0
        ? "perm"
        : "physical";
    const unitBfv = itemValueForMode(cat, mode);
    const existing = out.find((x) => x.slug === slug && x.mode === mode);
    if (existing) {
      existing.qty += 1;
    } else {
      out.push({
        slug: cat.slug,
        name: cat.name,
        category: cat.category,
        qty: 1,
        unit_bfv: unitBfv,
        mode,
      });
    }
    if (out.length >= 4) break;
  }
  return out;
}

function toCalcSlots(entries: BagEntry[]): CalcSlotItem[] {
  return entries
    .filter((e) => !isIntentSlug(e.slug))
    .map((e) => ({
      slug: e.slug,
      mode: e.mode === "perm" ? "perm" : "physical",
      qty: Math.max(1, e.qty || 1),
    }));
}

export function TradesPage({
  lang,
  session,
  banState,
  catalog,
  catalogMap,
  profiles,
  bags,
  myBag,
  myBagCounts,
  listings,
  blacklist,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  routeQuery,
  sellerFilter,
  onChangeSellerFilter,
  onNavigate,
  onOpenDm,
  onRequireLogin,
  onReportSeller,
  onReloadPublicData,
  onStatusNotice,
  hub,
}: {
  lang: Lang;
  session: Session | null;
  banState: { banned: boolean; reason: string };
  catalog: CatalogItem[];
  catalogMap: Map<string, CatalogItem>;
  profiles: Record<string, ProfileRow>;
  bags: BagSnapshotRow[];
  myBag: BagSnapshotRow | null;
  myBagCounts: Map<string, number>;
  listings: MarketListingRow[];
  blacklist: ScammerBlacklistRow[];
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  routeQuery: URLSearchParams;
  sellerFilter: string;
  onChangeSellerFilter: (val: string) => void;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
  onOpenDm: (otherUid: string) => void;
  onRequireLogin: () => void;
  onReportSeller: (sellerId: string) => void;
  onReloadPublicData: () => void;
  onStatusNotice: (msg: string) => void;
  hub: ReturnType<typeof useTradesHub>;
}) {
  const currentUserId = session?.user?.id ?? null;

  const [subTab, setSubTab] = useState<TradesSubTab>("all");
  const [typeFilter, setTypeFilter] = useState<"all" | "trade" | "cash_sell" | "cash_buy">("all");
  const [onlyBagVerified, setOnlyBagVerified] = useState(false);
  const [onlyOpenOffers, setOnlyOpenOffers] = useState(false);
  const [intentFilter, setIntentFilter] = useState<"all" | "offers" | "upgrade" | "downgrade" | "overpay">("all");
  const [sortBy, setSortBy] = useState<TradesSort>("newest");

  // Modals
  const [offerModalListing, setOfferModalListing] = useState<MarketListingRow | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [focusedListingId, setFocusedListingId] = useState<number | null>(null);
  const [rateTarget, setRateTarget] = useState<{
    uid: string;
    name: string;
    listingId: number | null;
  } | null>(null);

  // Create Trade Form State
  const [draftType, setDraftType] = useState<"trade" | "cash_sell" | "cash_buy">("trade");
  const [draftOffering, setDraftOffering] = useState<BagEntry[]>([]);
  const [draftWanting, setDraftWanting] = useState<BagEntry[]>([]);
  const [draftNotLooking, setDraftNotLooking] = useState<string[]>([]);
  const [draftOpenToOffers, setDraftOpenToOffers] = useState(false);
  const [draftPricingMode, setDraftPricingMode] = useState<"site" | "custom">("site");
  const [draftCashEgp, setDraftCashEgp] = useState("");
  const [draftNotes, setDraftNotes] = useState("");
  const [draftError, setDraftError] = useState("");
  const [draftSubmitting, setDraftSubmitting] = useState(false);
  const [draftPickerTarget, setDraftPickerTarget] = useState<
    "offering" | "wanting" | "not_looking" | null
  >(null);

  const qStr = routeQuery.toString();

  // Consume Calculator -> Trades draft query params & ValueList item filter
  useEffect(() => {
    const itemSlug = (routeQuery.get("item") || "").trim().toLowerCase();
    if (itemSlug) {
      const cat = catalogMap.get(itemSlug);
      onChangeSellerFilter(cat?.name || itemSlug);
    }

    const draftG = routeQuery.get("draft_g");
    const draftT = routeQuery.get("draft_t");
    const draftKind = routeQuery.get("draft_type");
    if ((draftG || draftT || draftKind) && catalogMap.size > 0) {
      const parsedG = parseDraftSlots(draftG, catalogMap);
      const parsedT = parseDraftSlots(draftT, catalogMap);
      setDraftOffering(parsedG);
      setDraftWanting(parsedT);
      if (draftKind === "cash_sell" || draftKind === "cash_buy" || draftKind === "trade") {
        setDraftType(draftKind);
      } else {
        setDraftType("trade");
      }
      setDraftError("");
      setCreateOpen(true);
      const cleanUrl = buildHashUrl("/trades", itemSlug ? { item: itemSlug } : undefined);
      window.history.replaceState(null, "", cleanUrl);
    }
  }, [qStr, catalogMap]);

  const activeListings = useMemo(
    () =>
      listings.filter((l) => {
        const s = profiles[l.seller_id];
        return Boolean(s && !s.is_banned);
      }),
    [listings, profiles]
  );

  const allFilteredListings = useMemo(() => {
    const q = sellerFilter.trim().toLowerCase();
    const list = activeListings.filter((l) => {
      if (typeFilter !== "all" && l.listing_type !== typeFilter) return false;
      if (onlyBagVerified && !l.bag_verified) return false;
      if (onlyOpenOffers && !l.open_to_offers) return false;
      if (intentFilter !== "all") {
        const targetIntentSlug = `__intent:${intentFilter}`;
        const hasIntent = (l.wanting_json ?? []).some((x) => x.slug === targetIntentSlug);
        const matchesOffersFallback =
          intentFilter === "offers" && Boolean(l.open_to_offers);
        if (!hasIntent && !matchesOffersFallback) return false;
      }
      if (q) {
        const s = profiles[l.seller_id];
        const hitOffer = (l.offering_json ?? []).some(
          (x) => x.name.toLowerCase().includes(q) || x.slug.toLowerCase().includes(q)
        );
        const hitWant = (l.wanting_json ?? []).some(
          (x) => x.name.toLowerCase().includes(q) || x.slug.toLowerCase().includes(q)
        );
        const hitSeller =
          (s?.display_name || "").toLowerCase().includes(q) ||
          (s?.roblox_username || "").toLowerCase().includes(q);
        if (!hitOffer && !hitWant && !hitSeller) return false;
      }
      return true;
    });

    const sorted = [...list];
    if (sortBy === "highest_val") {
      sorted.sort((a, b) => (b.offering_bfv || 0) - (a.offering_bfv || 0));
    } else if (sortBy === "best_profit") {
      sorted.sort((a, b) => {
        const pa = (a.offering_bfv || 0) - (a.wanting_bfv || 0);
        const pb = (b.offering_bfv || 0) - (b.wanting_bfv || 0);
        return pb - pa;
      });
    } else {
      sorted.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
    }
    return sorted;
  }, [
    activeListings,
    profiles,
    sellerFilter,
    typeFilter,
    onlyBagVerified,
    onlyOpenOffers,
    intentFilter,
    sortBy,
  ]);

  const forYouListings = useMemo(() => {
    if (!myBag || (myBag.items_json?.length ?? 0) === 0) return [];
    const matched = activeListings
      .filter(
        (l) =>
          l.seller_id !== currentUserId &&
          l.listing_type === "trade" &&
          (l.wanting_json ?? []).some((x) => !isIntentSlug(x.slug))
      )
      .map((l) => ({
        listing: l,
        ev: evaluateListingForMyBag(l, myBagCounts),
      }))
      .filter((x) => x.ev.status === "CAN_DO_NOW" || x.ev.status === "NEAR_MATCH");

    matched.sort((a, b) => {
      if (a.ev.status !== b.ev.status) {
        return a.ev.status === "CAN_DO_NOW" ? -1 : 1;
      }
      return b.ev.profitBfv - a.ev.profitBfv;
    });
    return matched.map((m) => m.listing);
  }, [activeListings, currentUserId, myBag, myBagCounts]);

  const savedListings = useMemo(
    () => activeListings.filter((l) => hub.savedListingIds.has(l.id)),
    [activeListings, hub.savedListingIds]
  );

  const myOwnListings = useMemo(
    () =>
      currentUserId
        ? listings.filter((l) => l.seller_id === currentUserId)
        : [],
    [listings, currentUserId]
  );

  const listingById = useMemo(() => {
    const m = new Map<number, MarketListingRow>();
    for (const l of listings) m.set(l.id, l);
    return m;
  }, [listings]);

  const verifiedSellersList = useMemo(() => {
    const bagByUid = new Map<string, BagSnapshotRow>();
    for (const b of bags) bagByUid.set(b.user_id, b);

    return Object.values(profiles)
      .filter(
        (p) =>
          !p.is_banned &&
          (p.roblox_verified || p.desktop_verified || p.is_seller)
      )
      .sort((a, b) => {
        const aScore = (a.desktop_verified ? 50 : 0) + (a.roblox_verified ? 30 : 0) + a.trust_score;
        const bScore = (b.desktop_verified ? 50 : 0) + (b.roblox_verified ? 30 : 0) + b.trust_score;
        return bScore - aScore;
      })
      .map((p) => ({ profile: p, bag: bagByUid.get(p.id) ?? null }));
  }, [profiles, bags]);

  // Create Trade Modal derived math
  const draftOfferingBfv = useMemo(
    () =>
      draftOffering.reduce((sum, e) => {
        const cat = catalogMap.get(e.slug);
        const uv = cat
          ? itemValueForMode(cat, e.mode === "perm" ? "perm" : "physical")
          : e.unit_bfv || 0;
        return sum + uv * Math.max(1, e.qty || 1);
      }, 0),
    [draftOffering, catalogMap]
  );

  const draftWantingBfv = useMemo(
    () =>
      draftWanting.reduce((sum, e) => {
        if (isIntentSlug(e.slug)) return sum;
        const cat = catalogMap.get(e.slug);
        const uv = cat
          ? itemValueForMode(cat, e.mode === "perm" ? "perm" : "physical")
          : e.unit_bfv || 0;
        return sum + uv * Math.max(1, e.qty || 1);
      }, 0),
    [draftWanting, catalogMap]
  );

  const draftBeli = useMemo(() => {
    if (draftType !== "trade") return { beliOk: true, beliDiffPct: 0 };
    return computeMixedBeliCheckAndFiller(
      toCalcSlots(draftOffering),
      toCalcSlots(draftWanting),
      catalogMap
    );
  }, [draftType, draftOffering, draftWanting, catalogMap]);

  const draftBagVerifiedPreview = useMemo(
    () => verifyOfferingAgainstBag(myBag, draftOffering),
    [myBag, draftOffering]
  );

  const draftFairCash = useMemo(
    () =>
      computeBagCashTotals(
        draftOffering,
        catalogMap,
        kitsuneBfv,
        anchorEgp,
        usdtEgp,
        "physical"
      ),
    [draftOffering, catalogMap, kitsuneBfv, anchorEgp, usdtEgp]
  );

  function toggleDraftIntent(key: TradeIntentKey) {
    const meta = TRADE_INTENTS.find((it) => it.key === key);
    if (!meta) return;
    setDraftWanting((prev) => {
      if (prev.some((x) => x.slug === meta.slug)) {
        return prev.filter((x) => x.slug !== meta.slug);
      }
      if (prev.length >= 4) return prev;
      return [...prev, intentToBagEntry(meta)];
    });
    if (key === "offers") {
      setDraftOpenToOffers(true);
    }
  }

  function addDraftItem(target: "offering" | "wanting" | "not_looking", it: CatalogItem, mode: "physical" | "perm") {
    if (target === "not_looking") {
      setDraftNotLooking((prev) => (prev.includes(it.slug) ? prev : [...prev, it.slug].slice(0, 6)));
      return;
    }
    const cleanMode: "physical" | "perm" = isSpecialCatalogItem(it) ? "physical" : mode;
    const unitBfv = itemValueForMode(it, cleanMode);
    const setter = target === "offering" ? setDraftOffering : setDraftWanting;
    setter((prev) => {
      if (prev.length >= 4) return prev;
      const existing = prev.find((x) => x.slug === it.slug && x.mode === cleanMode);
      if (existing) {
        return prev.map((x) =>
          x.slug === it.slug && x.mode === cleanMode ? { ...x, qty: Math.min(99, x.qty + 1) } : x
        );
      }
      return [
        ...prev,
        {
          slug: it.slug,
          name: it.name,
          category: it.category,
          qty: 1,
          unit_bfv: unitBfv,
          mode: cleanMode,
        },
      ];
    });
  }

  async function handlePostListing(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned) {
      onRequireLogin();
      return;
    }
    setDraftError("");

    const linkCheck = validateUserTextForScamLinks(draftNotes);
    if (!linkCheck.safe) {
      setDraftError(
        lang === "ar"
          ? `⚠️ ممنوع نشر روابط مشبوهة أو غير موثّقة (${linkCheck.blockedDomains.join(", ")}). يُسمح فقط بـ roblox.com و bloxfruitsvalues.com.`
          : `⚠️ ${linkCheck.reason}`
      );
      return;
    }

    if (draftOffering.length === 0) {
      setDraftError(t(lang, "draftNeedOfferingError"));
      return;
    }

    let egpVal: number | null = null;
    let usdtVal: number | null = null;
    if (draftType !== "trade") {
      if (draftPricingMode === "site") {
        egpVal = Number(draftFairCash.fairEgp.toFixed(1));
        usdtVal = Number(draftFairCash.fairUsdt.toFixed(2));
      } else {
        egpVal = draftCashEgp ? Number(draftCashEgp) : null;
        usdtVal = egpVal && usdtEgp > 0 ? Number((egpVal / usdtEgp).toFixed(2)) : null;
      }
    }

    const hasAnyPerm =
      draftOffering.some((x) => x.mode === "perm") ||
      draftWanting.some((x) => x.mode === "perm");

    setDraftSubmitting(true);
    try {
      await supabase.from("profiles").update({ is_seller: true }).eq("id", session.user.id);
      const { error } = await supabase.from("market_listings").insert({
        seller_id: session.user.id,
        listing_type: draftType,
        mode: hasAnyPerm ? "perm" : "physical",
        offering_json: draftOffering,
        wanting_json: draftType === "trade" ? draftWanting : [],
        offering_bfv: Math.round(draftOfferingBfv),
        wanting_bfv: draftType === "trade" ? Math.round(draftWantingBfv) : 0,
        cash_price_egp: egpVal,
        cash_price_usdt: usdtVal,
        beli_ok: draftBeli.beliOk,
        notes: draftNotes.trim().slice(0, 240),
        open_to_offers: draftOpenToOffers,
        not_looking_for: draftNotLooking,
        bag_verified: draftBagVerifiedPreview,
      });
      if (error) {
        setDraftError(error.message);
        return;
      }

      setCreateOpen(false);
      setDraftOffering([]);
      setDraftWanting([]);
      setDraftNotLooking([]);
      setDraftNotes("");
      setDraftCashEgp("");
      onStatusNotice(
        lang === "ar"
          ? "✓ تم نشر عرضك في سوق التريد بنجاح!"
          : "✓ Trade listing posted to Trades Hub!"
      );
      onReloadPublicData();
    } finally {
      setDraftSubmitting(false);
    }
  }

  async function handleCompleteListing(listingId: number) {
    if (!currentUserId) return;
    const { error } = await supabase
      .from("market_listings")
      .update({ status: "completed" })
      .eq("id", listingId)
      .eq("seller_id", currentUserId);
    if (error) {
      onStatusNotice(error.message);
      return;
    }
    onStatusNotice(lang === "ar" ? "✓ تم إغلاق العرض كمكتمل." : "✓ Listing marked completed.");
    onReloadPublicData();
  }

  async function handleCancelListing(listingId: number) {
    if (!currentUserId) return;
    const { error } = await supabase
      .from("market_listings")
      .update({ status: "cancelled" })
      .eq("id", listingId)
      .eq("seller_id", currentUserId);
    if (error) {
      onStatusNotice(error.message);
      return;
    }
    onStatusNotice(lang === "ar" ? "✓ تم إلغاء العرض." : "✓ Listing cancelled.");
    onReloadPublicData();
  }

  function renderCardsGrid(rows: MarketListingRow[], emptyMsg: string) {
    if (rows.length === 0) {
      return <div className="muted" style={{ padding: 18 }}>{emptyMsg}</div>;
    }
    return (
      <div className="trades-hub-grid">
        {rows.map((l) => (
          <TradeListingCard
            key={l.id}
            lang={lang}
            listing={l}
            seller={profiles[l.seller_id]}
            catalogMap={catalogMap}
            blacklist={blacklist}
            currentUserId={currentUserId}
            hasMyBag={Boolean(myBag && (myBag.items_json?.length ?? 0) > 0)}
            myBagCounts={myBagCounts}
            isSaved={hub.savedListingIds.has(l.id)}
            kitsuneBfv={kitsuneBfv}
            anchorEgp={anchorEgp}
            usdtEgp={usdtEgp}
            onMakeOffer={(row) => {
              if (!session?.user) {
                onRequireLogin();
                return;
              }
              setOfferModalListing(row);
            }}
            onToggleSave={(id) => {
              if (!session?.user) {
                onRequireLogin();
                return;
              }
              hub.toggleSaveListing(id);
            }}
            onOpenDm={(uid) => {
              if (!session?.user) {
                onRequireLogin();
                return;
              }
              onOpenDm(uid);
            }}
            onNavigate={onNavigate}
            onViewOffers={(row) => {
              setFocusedListingId(row.id);
              setSubTab("my_trades");
            }}
            onCompleteListing={handleCompleteListing}
            onCancelListing={handleCancelListing}
            onReportSeller={onReportSeller}
          />
        ))}
      </div>
    );
  }

  const visibleIncomingOffers = useMemo(() => {
    if (focusedListingId) {
      return hub.incomingOffers.filter((o) => o.listing_id === focusedListingId);
    }
    return hub.incomingOffers;
  }, [hub.incomingOffers, focusedListingId]);

  const pendingIncomingCount = useMemo(
    () => hub.incomingOffers.filter((o) => o.status === "pending").length,
    [hub.incomingOffers]
  );

  return (
    <>
      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0 }} className="gold">
              {t(lang, "tradesHubTitle")}
            </h3>
            <div className="muted">{t(lang, "tradesHubSub")}</div>
          </div>

          <button
            type="button"
            className="btn btn-green"
            onClick={() => {
              if (!session?.user || banState.banned) {
                onRequireLogin();
                return;
              }
              setDraftError("");
              setCreateOpen(true);
            }}
          >
            ➕ {t(lang, "postTradeBtn")}
          </button>
        </div>

        <div className="controls-row" style={{ gap: 6 }}>
          <button
            type="button"
            className={`chip-btn ${subTab === "all" ? "active" : ""}`}
            onClick={() => setSubTab("all")}
          >
            🌐 {t(lang, "subTabAllTrades")} ({activeListings.length})
          </button>
          <button
            type="button"
            className={`chip-btn ${subTab === "for_you" ? "active" : ""}`}
            onClick={() => setSubTab("for_you")}
          >
            ✨ {t(lang, "subTabForYou")} ({forYouListings.length})
          </button>
          <button
            type="button"
            className={`chip-btn ${subTab === "saved" ? "active" : ""}`}
            onClick={() => setSubTab("saved")}
          >
            ★ {t(lang, "subTabSaved")} ({savedListings.length})
          </button>
          <button
            type="button"
            className={`chip-btn ${subTab === "my_trades" ? "active" : ""}`}
            onClick={() => {
              setFocusedListingId(null);
              setSubTab("my_trades");
            }}
          >
            📥 {t(lang, "subTabMyTrades")}
            {pendingIncomingCount > 0 && (
              <span className="notif-badge" style={{ marginInlineStart: 6 }}>
                {pendingIncomingCount}
              </span>
            )}
          </button>
          <button
            type="button"
            className={`chip-btn ${subTab === "verified_sellers" ? "active" : ""}`}
            onClick={() => setSubTab("verified_sellers")}
          >
            🛡️ {t(lang, "subTabVerifiedSellers")} ({verifiedSellersList.length})
          </button>
        </div>
      </section>

      {subTab === "all" && (
        <section className="card">
          <div className="controls-row" style={{ marginBottom: 10 }}>
            <input
              className="input"
              style={{ flex: 1, minWidth: 210 }}
              placeholder={t(lang, "searchFruitPh")}
              value={sellerFilter}
              onChange={(e) => onChangeSellerFilter(e.target.value)}
            />
            {sellerFilter && (
              <button type="button" className="btn" onClick={() => onChangeSellerFilter("")}>
                ✕
              </button>
            )}
            <select
              value={typeFilter}
              onChange={(e) =>
                setTypeFilter(e.target.value as "all" | "trade" | "cash_sell" | "cash_buy")
              }
            >
              <option value="all">{t(lang, "filterAllTypes")}</option>
              <option value="trade">{t(lang, "typeTrade")}</option>
              <option value="cash_sell">{t(lang, "typeCashSell")}</option>
              <option value="cash_buy">{t(lang, "typeCashBuy")}</option>
            </select>
            <select
              value={intentFilter}
              onChange={(e) =>
                setIntentFilter(
                  e.target.value as "all" | "offers" | "upgrade" | "downgrade" | "overpay"
                )
              }
            >
              <option value="all">{t(lang, "filterAllIntents")}</option>
              <option value="offers">🤝 {t(lang, "intentOffers")}</option>
              <option value="upgrade">⬆️ {t(lang, "intentUpgrade")}</option>
              <option value="downgrade">⬇️ {t(lang, "intentDowngrade")}</option>
              <option value="overpay">🔥 {t(lang, "intentOverpay")}</option>
            </select>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as TradesSort)}
            >
              <option value="newest">{t(lang, "sortNewest")}</option>
              <option value="highest_val">{t(lang, "sortHighestVal")}</option>
              <option value="best_profit">{t(lang, "sortBestProfit")}</option>
            </select>
          </div>

          <div className="controls-row" style={{ marginBottom: 12, gap: 12 }}>
            <label className="controls-row" style={{ gap: 5 }}>
              <input
                type="checkbox"
                checked={onlyBagVerified}
                onChange={(e) => setOnlyBagVerified(e.target.checked)}
              />
              🛡️ {t(lang, "filterBagVerified")}
            </label>
            <label className="controls-row" style={{ gap: 5 }}>
              <input
                type="checkbox"
                checked={onlyOpenOffers}
                onChange={(e) => setOnlyOpenOffers(e.target.checked)}
              />
              ✨ {t(lang, "filterOpenOffers")}
            </label>
          </div>

          {renderCardsGrid(allFilteredListings, t(lang, "noListingsFound"))}
        </section>
      )}

      {subTab === "for_you" && (
        <section className="card">
          {!session?.user ? (
            <div className="banner-info controls-row" style={{ justifyContent: "space-between" }}>
              <span>{t(lang, "forYouNeedLogin")}</span>
              <button type="button" className="btn btn-primary" onClick={onRequireLogin}>
                {t(lang, "signInGoogle")}
              </button>
            </div>
          ) : !myBag || (myBag.items_json?.length ?? 0) === 0 ? (
            <div className="banner-info controls-row" style={{ justifyContent: "space-between" }}>
              <span>{t(lang, "forYouEmptyBag")}</span>
              <button type="button" className="btn btn-primary" onClick={() => onNavigate("/bags")}>
                🎒 {t(lang, "tabBags")}
              </button>
            </div>
          ) : (
            renderCardsGrid(forYouListings, t(lang, "forYouNoMatch"))
          )}
        </section>
      )}

      {subTab === "saved" && (
        <section className="card">
          {!session?.user ? (
            <div className="banner-info controls-row" style={{ justifyContent: "space-between" }}>
              <span>{t(lang, "needLoginMsg")}</span>
              <button type="button" className="btn btn-primary" onClick={onRequireLogin}>
                {t(lang, "signInGoogle")}
              </button>
            </div>
          ) : (
            renderCardsGrid(savedListings, t(lang, "noSavedListings"))
          )}
        </section>
      )}

      {subTab === "my_trades" && (
        <>
          {!session?.user ? (
            <section className="card">
              <div className="banner-info controls-row" style={{ justifyContent: "space-between" }}>
                <span>{t(lang, "needLoginMsg")}</span>
                <button type="button" className="btn btn-primary" onClick={onRequireLogin}>
                  {t(lang, "signInGoogle")}
                </button>
              </div>
            </section>
          ) : (
            <>
              <section className="card">
                <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
                  <h4 style={{ margin: 0 }} className="gold">
                    📥 {t(lang, "incomingOffersTitle")} ({visibleIncomingOffers.length})
                  </h4>
                  {focusedListingId && (
                    <button type="button" className="btn" onClick={() => setFocusedListingId(null)}>
                      {t(lang, "showAllIncomingBtn")}
                    </button>
                  )}
                </div>

                {visibleIncomingOffers.length === 0 ? (
                  <div className="muted">{t(lang, "noIncomingOffers")}</div>
                ) : (
                  <div className="trades-offers-list">
                    {visibleIncomingOffers.map((off) => {
                      const bidder = profiles[off.bidder_id];
                      const parentListing = listingById.get(off.listing_id);
                      return (
                        <div key={off.id} className="trade-offer-row">
                          <div className="controls-row" style={{ justifyContent: "space-between" }}>
                            <div>
                              <strong>
                                <StyledUserName name={bidder?.display_name || "Bidder"} profile={bidder} lang={lang} />
                              </strong>{" "}
                              <span className="muted">→ #{off.listing_id}</span>
                              {parentListing && (
                                <span className="muted" style={{ fontSize: "0.78rem" }}>
                                  {" "}
                                  ({(parentListing.offering_json ?? []).map((x) => x.name).join(" + ")})
                                </span>
                              )}
                            </div>
                            <span
                              className={`badge ${
                                off.status === "accepted"
                                  ? "badge-hot"
                                  : off.status === "declined" || off.status === "withdrawn"
                                  ? "badge-warn"
                                  : "badge-gold"
                              }`}
                            >
                              {off.status}
                            </span>
                          </div>

                          <div className="controls-row" style={{ gap: 6, marginTop: 6 }}>
                            {(off.offered_json ?? []).map((x, idx) => (
                              <span key={`${off.id}-${x.slug}-${idx}`} className="trade-chip">
                                <FruitIcon
                                  slug={x.slug}
                                  name={x.name}
                                  iconUrl={catalogMap.get(x.slug)?.icon_url}
                                  size={18}
                                />
                                {x.name}
                                {x.mode === "perm" ? " (Perm)" : ""}
                              </span>
                            ))}
                            <strong className="gold">{formatValue(off.offered_bfv)}</strong>
                            {(off.cash_offer_egp || off.cash_offer_usdt) && (
                              <span className="green">
                                + {off.cash_offer_egp ?? 0} EGP (${off.cash_offer_usdt ?? 0})
                              </span>
                            )}
                          </div>

                          {off.note && <div className="muted" style={{ marginTop: 4 }}>💬 {off.note}</div>}

                          <div className="controls-row" style={{ marginTop: 8 }}>
                            {off.status === "pending" && (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-green"
                                  onClick={async () => {
                                    if (!parentListing) return;
                                    const res = await hub.acceptOfferWithDealRoom(off, parentListing);
                                    if (!res.ok) {
                                      onStatusNotice(res.error || "Failed to accept offer");
                                      return;
                                    }
                                    onStatusNotice(
                                      lang === "ar"
                                        ? "✅ تم قبول العرض وفتح غرفة الصفقة في الماسنجر!"
                                        : "✅ Offer accepted & Deal Room opened in Messenger!"
                                    );
                                    onOpenDm(res.bidderId || off.bidder_id);
                                  }}
                                >
                                  ✓ {t(lang, "acceptAndDealBtn")}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-danger"
                                  onClick={() => hub.updateOfferStatus(off.id, "declined")}
                                >
                                  ✕ {t(lang, "declineFriendBtn")}
                                </button>
                              </>
                            )}
                            {off.status === "accepted" && (
                              <>
                                <span className={`badge ${off.seller_confirmed ? "badge-hot" : "badge-neutral"}`}>
                                  {t(lang, "sellerConfirmedLabel")}: {off.seller_confirmed ? "✓" : "⏳"}
                                </span>
                                <span className={`badge ${off.bidder_confirmed ? "badge-hot" : "badge-neutral"}`}>
                                  {t(lang, "bidderConfirmedLabel")}: {off.bidder_confirmed ? "✓" : "⏳"}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-green"
                                  disabled={Boolean(off.seller_confirmed)}
                                  onClick={async () => {
                                    const res = await hub.confirmTradeDeal(off.id);
                                    if (!res.ok) {
                                      onStatusNotice(res.error || "Failed to confirm trade");
                                      return;
                                    }
                                    onStatusNotice(
                                      res.completed
                                        ? t(lang, "dealVerifiedBothMsg")
                                        : t(lang, "dealConfirmed1of2Msg")
                                    );
                                  }}
                                >
                                  {off.seller_confirmed
                                    ? `⏳ ${t(lang, "confirmed1of2Btn")}`
                                    : `✅ ${t(lang, "confirmDealBtn")}`}
                                </button>
                              </>
                            )}
                            {off.status === "completed" && (
                              <>
                                <span className="badge badge-hot">
                                  ✅ {t(lang, "verifiedCompletedBadge")}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-primary"
                                  onClick={() =>
                                    setRateTarget({
                                      uid: off.bidder_id,
                                      name: bidder?.display_name || "Trader",
                                      listingId: off.listing_id,
                                    })
                                  }
                                >
                                  ⭐ {t(lang, "rateTraderBtn")}
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              className="btn"
                              onClick={() => onOpenDm(off.bidder_id)}
                            >
                              💬 {t(lang, "openDmBtn")}
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="card">
                <h4 style={{ marginTop: 0 }} className="gold">
                  📤 {t(lang, "mySentOffersTitle")} ({hub.sentOffers.length})
                </h4>
                {hub.sentOffers.length === 0 ? (
                  <div className="muted">{t(lang, "noSentOffers")}</div>
                ) : (
                  <div className="trades-offers-list">
                    {hub.sentOffers.map((off) => {
                      const parent = listingById.get(off.listing_id);
                      const roomPeerUid = (off.dm_room_key || "")
                        .split(":")
                        .slice(1)
                        .find((u) => u && u !== currentUserId);
                      const targetSellerId = parent?.seller_id || roomPeerUid || null;
                      const seller = targetSellerId ? profiles[targetSellerId] : undefined;
                      return (
                        <div key={off.id} className="trade-offer-row">
                          <div className="controls-row" style={{ justifyContent: "space-between" }}>
                            <div>
                              <strong>#{off.listing_id}</strong>{" "}
                              {seller && <span className="muted">({seller.display_name})</span>}
                            </div>
                            <span
                              className={`badge ${
                                off.status === "accepted"
                                  ? "badge-hot"
                                  : off.status === "declined" || off.status === "withdrawn"
                                  ? "badge-warn"
                                  : "badge-gold"
                              }`}
                            >
                              {off.status}
                            </span>
                          </div>
                          <div className="controls-row" style={{ gap: 6, marginTop: 6 }}>
                            {(off.offered_json ?? []).map((x, idx) => (
                              <span key={`sent-${off.id}-${x.slug}-${idx}`} className="trade-chip">
                                <FruitIcon
                                  slug={x.slug}
                                  name={x.name}
                                  iconUrl={catalogMap.get(x.slug)?.icon_url}
                                  size={18}
                                />
                                {x.name}
                              </span>
                            ))}
                            <strong className="gold">{formatValue(off.offered_bfv)}</strong>
                          </div>
                          <div className="controls-row" style={{ marginTop: 8 }}>
                            {off.status === "pending" && (
                              <button
                                type="button"
                                className="btn btn-danger"
                                onClick={() => hub.updateOfferStatus(off.id, "withdrawn")}
                              >
                                {t(lang, "withdrawOfferBtn")}
                              </button>
                            )}
                            {off.status === "accepted" && (
                              <>
                                <span className={`badge ${off.seller_confirmed ? "badge-hot" : "badge-neutral"}`}>
                                  {t(lang, "sellerConfirmedLabel")}: {off.seller_confirmed ? "✓" : "⏳"}
                                </span>
                                <span className={`badge ${off.bidder_confirmed ? "badge-hot" : "badge-neutral"}`}>
                                  {t(lang, "bidderConfirmedLabel")}: {off.bidder_confirmed ? "✓" : "⏳"}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-green"
                                  disabled={Boolean(off.bidder_confirmed)}
                                  onClick={async () => {
                                    const res = await hub.confirmTradeDeal(off.id);
                                    if (!res.ok) {
                                      onStatusNotice(res.error || "Failed to confirm trade");
                                      return;
                                    }
                                    onStatusNotice(
                                      res.completed
                                        ? t(lang, "dealVerifiedBothMsg")
                                        : t(lang, "dealConfirmed1of2Msg")
                                    );
                                  }}
                                >
                                  {off.bidder_confirmed
                                    ? `⏳ ${t(lang, "confirmed1of2Btn")}`
                                    : `✅ ${t(lang, "confirmDealBtn")}`}
                                </button>
                              </>
                            )}
                            {off.status === "completed" && targetSellerId && (
                              <>
                                <span className="badge badge-hot">
                                  ✅ {t(lang, "verifiedCompletedBadge")}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-primary"
                                  onClick={() =>
                                    setRateTarget({
                                      uid: targetSellerId,
                                      name: seller?.display_name || "Trader",
                                      listingId: off.listing_id,
                                    })
                                  }
                                >
                                  ⭐ {t(lang, "rateTraderBtn")}
                                </button>
                              </>
                            )}
                            {targetSellerId && (
                              <button
                                type="button"
                                className="btn"
                                onClick={() => onOpenDm(targetSellerId)}
                              >
                                💬 {t(lang, "openDmBtn")}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="card">
                <h4 style={{ marginTop: 0 }} className="gold">
                  🏷️ {t(lang, "myPostedListingsTitle")} ({myOwnListings.length})
                </h4>
                {renderCardsGrid(myOwnListings, t(lang, "noOwnListings"))}
              </section>
            </>
          )}
        </>
      )}

      {subTab === "verified_sellers" && (
        <section className="card">
          <h4 style={{ marginTop: 0 }} className="gold">
            🛡️ {t(lang, "verifiedSellersDirTitle")}
          </h4>
          <div className="trades-hub-grid">
            {verifiedSellersList.map(({ profile, bag }) => (
              <article key={profile.id} className="trade-pro-card">
                <div className="trade-card-head">
                  <div className="controls-row" style={{ gap: 9, flexWrap: "nowrap" }}>
                    {profile.avatar_url ? (
                      <img src={profile.avatar_url} alt={profile.display_name} className="trade-avatar" />
                    ) : (
                      <div className="trade-avatar fallback">
                        {profile.display_name.slice(0, 1).toUpperCase()}
                      </div>
                    )}
                    <div>
                      <div>
                        <strong>
                          <StyledUserName name={profile.display_name} profile={profile} lang={lang} showTitle />
                        </strong>
                      </div>
                      <div className="muted" style={{ fontSize: "0.78rem" }}>
                        {profile.roblox_verified ? `@${profile.roblox_username}` : "Web Member"}
                      </div>
                    </div>
                  </div>
                  <span className="badge badge-neutral">Trust {profile.trust_score}%</span>
                </div>

                <div className="controls-row" style={{ gap: 5 }}>
                  {profile.desktop_verified && (
                    <span className="badge badge-hot">{t(lang, "desktopSyncedBadge")}</span>
                  )}
                  {profile.roblox_verified && (
                    <span className="badge badge-gold">{t(lang, "robloxVerifiedBadge")}</span>
                  )}
                  {bag && (
                    <span className="badge badge-neutral">
                      🎒 {formatValue(bag.total_bfv)}
                    </span>
                  )}
                </div>

                <div className="trade-card-footer">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => {
                      if (!session?.user) {
                        onRequireLogin();
                        return;
                      }
                      onOpenDm(profile.id);
                    }}
                  >
                    💬 {t(lang, "dmChatBtn")}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      onChangeSellerFilter(profile.roblox_username || profile.display_name);
                      setSubTab("all");
                    }}
                  >
                    🔍 {t(lang, "viewSellerListingsBtn")}
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      {/* Create Trade Modal */}
      {createOpen && (
        <div
          className="cmd-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCreateOpen(false);
          }}
        >
          <div className="picker-modal" style={{ width: "min(820px, 95vw)" }} dir={lang === "ar" ? "rtl" : "ltr"}>
            <div className="picker-head">
              <strong className="gold">➕ {t(lang, "postTradeBtn")}</strong>
              <button
                type="button"
                className="btn"
                style={{ padding: "3px 9px", fontSize: "0.78rem" }}
                onClick={() => setCreateOpen(false)}
              >
                ✕
              </button>
            </div>

            <form
              onSubmit={handlePostListing}
              style={{ padding: 14, overflowY: "auto", display: "flex", flexDirection: "column", gap: 12 }}
            >
              <div className="controls-row" style={{ justifyContent: "space-between" }}>
                <div className="controls-row">
                  <select
                    value={draftType}
                    onChange={(e) =>
                      setDraftType(e.target.value as "trade" | "cash_sell" | "cash_buy")
                    }
                  >
                    <option value="trade">{t(lang, "typeTrade")}</option>
                    <option value="cash_sell">{t(lang, "typeCashSell")}</option>
                    <option value="cash_buy">{t(lang, "typeCashBuy")}</option>
                  </select>

                  <label className="controls-row" style={{ gap: 5 }}>
                    <input
                      type="checkbox"
                      checked={draftOpenToOffers}
                      onChange={(e) => setDraftOpenToOffers(e.target.checked)}
                    />
                    ✨ {t(lang, "openToOffersPill")}
                  </label>
                </div>

                {draftBagVerifiedPreview && (
                  <span className="badge badge-hot">
                    🛡️ {t(lang, "bagVerifiedPreview")}
                  </span>
                )}
              </div>

              {/* Offering Builder */}
              <div className="trade-side-box">
                <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                  <strong className="green">
                    🟢 {t(lang, "offeringLabel")} ({draftOffering.length}/4) •{" "}
                    {formatValue(draftOfferingBfv)}
                  </strong>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={draftOffering.length >= 4}
                    onClick={() => setDraftPickerTarget("offering")}
                  >
                    ➕ {t(lang, "calcAddSlot")}
                  </button>
                </div>

                {myBag && (myBag.items_json?.length ?? 0) > 0 && (
                  <div className="controls-row" style={{ gap: 5, marginBottom: 8 }}>
                    <span className="muted" style={{ fontSize: "0.76rem" }}>
                      {t(lang, "quickPickFromBag")}:
                    </span>
                    {myBag.items_json.slice(0, 6).map((b) => {
                      const cat = catalogMap.get(b.slug);
                      if (!cat) return null;
                      return (
                        <button
                          key={`qb-${b.slug}`}
                          type="button"
                          className="chip-btn small"
                          disabled={draftOffering.length >= 4}
                          onClick={() => addDraftItem("offering", cat, "physical")}
                        >
                          + {cat.name}
                        </button>
                      );
                    })}
                  </div>
                )}

                <div className="controls-row" style={{ gap: 6 }}>
                  {draftOffering.map((x, idx) => (
                    <span key={`do-${x.slug}-${idx}`} className="trade-chip">
                      <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={20} />
                      <span>
                        {x.qty > 1 ? `${x.qty}× ` : ""}
                        {x.name}
                      </span>
                      <span className={`badge ${x.mode === "perm" ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.66rem", padding: "0 5px" }}>
                        {x.mode === "perm" ? "Perm" : "Phys"}
                      </span>
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ padding: "1px 6px", fontSize: "0.7rem" }}
                        onClick={() => setDraftOffering((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                  {draftOffering.length === 0 && (
                    <span className="muted">{t(lang, "offerNoItemsYet")}</span>
                  )}
                </div>
              </div>

              {/* Looking For OR Cash Price */}
              {draftType === "trade" ? (
                <div className="trade-side-box">
                  <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                    <strong className="gold">
                      🟡 {t(lang, "lookingForLabel")} ({draftWanting.length}/4) •{" "}
                      {formatValue(draftWantingBfv)}
                    </strong>
                    <button
                      type="button"
                      className="btn"
                      disabled={draftWanting.length >= 4}
                      onClick={() => setDraftPickerTarget("wanting")}
                    >
                      ➕ {t(lang, "calcAddSlot")}
                    </button>
                  </div>
                  <div className="intent-quick-row">
                    <span className="muted" style={{ fontSize: "0.75rem" }}>
                      {t(lang, "quickIntentTokensLabel")}:
                    </span>
                    {TRADE_INTENTS.map((meta) => {
                      const selected = draftWanting.some((x) => x.slug === meta.slug);
                      return (
                        <button
                          key={meta.slug}
                          type="button"
                          className={`intent-quick-btn ${meta.toneClass} ${selected ? "active" : ""}`}
                          disabled={!selected && draftWanting.length >= 4}
                          onClick={() => toggleDraftIntent(meta.key)}
                        >
                          <span>{meta.icon}</span>
                          <span>{intentLabel(meta, lang)}</span>
                        </button>
                      );
                    })}
                  </div>
                  <div className="controls-row" style={{ gap: 6, alignItems: "center" }}>
                    {draftWanting.map((x, idx) => {
                      const intent = getTradeIntent(x.slug);
                      if (intent) {
                        return (
                          <div
                            key={`dw-${x.slug}-${idx}`}
                            className={`intent-token-badge draft ${intent.toneClass}`}
                          >
                            <span className="intent-circle">{intent.icon}</span>
                            <span className="intent-label">{intentLabel(intent, lang)}</span>
                            <button
                              type="button"
                              className="intent-remove-btn"
                              onClick={() =>
                                setDraftWanting((prev) => prev.filter((_, i) => i !== idx))
                              }
                            >
                              ×
                            </button>
                          </div>
                        );
                      }
                      return (
                        <span key={`dw-${x.slug}-${idx}`} className="trade-chip">
                          <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={20} />
                          <span>
                            {x.qty > 1 ? `${x.qty}× ` : ""}
                            {x.name}
                          </span>
                          <span className={`badge ${x.mode === "perm" ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.66rem", padding: "0 5px" }}>
                            {x.mode === "perm" ? "Perm" : "Phys"}
                          </span>
                          <button
                            type="button"
                            className="btn btn-danger"
                            style={{ padding: "1px 6px", fontSize: "0.7rem" }}
                            onClick={() => setDraftWanting((prev) => prev.filter((_, i) => i !== idx))}
                          >
                            ×
                          </button>
                        </span>
                      );
                    })}
                    {draftWanting.length === 0 && (
                      <span className="muted">{t(lang, "wantOptionalHint")}</span>
                    )}
                  </div>
                </div>
              ) : (
                <div className="controls-row">
                  <select
                    value={draftPricingMode}
                    onChange={(e) => setDraftPricingMode(e.target.value as "site" | "custom")}
                  >
                    <option value="site">{t(lang, "priceModeSite")}</option>
                    <option value="custom">{t(lang, "priceModeCustom")}</option>
                  </select>
                  {draftPricingMode === "site" ? (
                    <span className="badge badge-hot">
                      🏷️ {draftFairCash.fairEgp.toFixed(1)} EGP (${draftFairCash.fairUsdt.toFixed(2)})
                    </span>
                  ) : (
                    <>
                      <input
                        className="input"
                        type="number"
                        step="0.5"
                        placeholder={t(lang, "offerCashEgpPh")}
                        value={draftCashEgp}
                        onChange={(e) => setDraftCashEgp(e.target.value)}
                      />
                      {draftCashEgp && usdtEgp > 0 && (
                        <span className="muted">
                          (${(Number(draftCashEgp) / usdtEgp).toFixed(2)} USDT)
                        </span>
                      )}
                    </>
                  )}
                </div>
              )}

              {/* Optional Not Looking For */}
              <div className="controls-row" style={{ justifyContent: "space-between" }}>
                <div className="controls-row" style={{ gap: 6 }}>
                  <span className="muted">🚫 {t(lang, "notLookingForLabel")}:</span>
                  {draftNotLooking.map((slug) => (
                    <button
                      key={`nl-${slug}`}
                      type="button"
                      className="btn"
                      style={{ padding: "2px 8px", fontSize: "0.76rem" }}
                      onClick={() => setDraftNotLooking((prev) => prev.filter((s) => s !== slug))}
                    >
                      {catalogMap.get(slug)?.name || slug} ×
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  className="btn"
                  style={{ fontSize: "0.78rem" }}
                  onClick={() => setDraftPickerTarget("not_looking")}
                >
                  + {t(lang, "addNotLookingBtn")}
                </button>
              </div>

              {draftType === "trade" &&
                draftWanting.some((x) => !isIntentSlug(x.slug)) && (
                <div className={`calc-beli-banner ${draftBeli.beliOk ? "ok" : "warn"}`}>
                  {draftBeli.beliOk
                    ? `✅ ${t(lang, "calcBeliValid")}`
                    : `⚠️ ${t(lang, "calcBeliInvalid")} (${draftBeli.beliDiffPct.toFixed(1)}% > 40%)`}
                </div>
              )}

              <textarea
                className="input"
                rows={2}
                maxLength={240}
                placeholder={t(lang, "offerNotePh")}
                value={draftNotes}
                onChange={(e) => setDraftNotes(e.target.value)}
              />

              {draftError && <div className="banner-ban">{draftError}</div>}

              <div className="controls-row" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setCreateOpen(false)}>
                  {t(lang, "cancelBtn")}
                </button>
                <button type="submit" className="btn btn-green" disabled={draftSubmitting}>
                  {draftSubmitting ? "..." : `✅ ${t(lang, "postTradeBtn")}`}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ItemPickerModal
        isOpen={draftPickerTarget !== null}
        onClose={() => setDraftPickerTarget(null)}
        catalog={catalog}
        lang={lang}
        allowPermToggle={draftPickerTarget !== "not_looking"}
        onSelect={(it, mode) => {
          if (draftPickerTarget) addDraftItem(draftPickerTarget, it, mode);
        }}
      />

      <MakeOfferModal
        isOpen={offerModalListing !== null}
        onClose={() => setOfferModalListing(null)}
        listing={offerModalListing}
        catalog={catalog}
        catalogMap={catalogMap}
        currentUserId={currentUserId}
        usdtEgp={usdtEgp}
        lang={lang}
        onSubmitOffer={hub.submitOffer}
        onOpenDm={(sellerId) => onOpenDm(sellerId)}
      />

      <RateTraderModal
        isOpen={rateTarget !== null}
        onClose={() => setRateTarget(null)}
        targetUserId={rateTarget?.uid ?? null}
        targetName={rateTarget?.name ?? ""}
        listingId={rateTarget?.listingId ?? null}
        lang={lang}
        onSubmitReview={async (params) => {
          const res = await hub.submitTraderReview(params);
          if (res.ok) {
            onStatusNotice(t(lang, "reviewSubmittedMsg"));
            onReloadPublicData();
          }
          return res;
        }}
      />
    </>
  );
}
