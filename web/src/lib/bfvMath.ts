import { isIntentSlug } from "./tradeIntents";
import { BagEntry, CalcSlotItem, CatalogItem, MarketListingRow } from "./types";

export type { CalcSlotItem };

export function formatValue(val: number): string {
  if (!Number.isFinite(val) || val <= 0) return "0";
  if (val >= 1_000_000_000) {
    return `${(val / 1_000_000_000).toFixed(2).replace(/\.?0+$/, "")}B`;
  }
  if (val >= 1_000_000) {
    return `${(val / 1_000_000).toFixed(2).replace(/\.?0+$/, "")}M`;
  }
  if (val >= 1_000) {
    return `${(val / 1_000).toFixed(1).replace(/\.?0+$/, "")}K`;
  }
  return String(Math.round(val));
}

export function computeCashValuation(
  bfvValue: number,
  kitsuneBfv: number,
  anchorEgp: number,
  usdtToEgp: number
): { fairEgp: number; fairUsdt: number; rate100mEgp: number } {
  if (bfvValue <= 0 || kitsuneBfv <= 0 || anchorEgp <= 0) {
    return { fairEgp: 0, fairUsdt: 0, rate100mEgp: 0 };
  }
  const units = bfvValue / kitsuneBfv;
  const fairEgp = units * anchorEgp;
  const fairUsdt = usdtToEgp > 0 ? fairEgp / usdtToEgp : 0;
  const rate100mEgp = anchorEgp / (kitsuneBfv / 100_000_000);
  return { fairEgp, fairUsdt, rate100mEgp };
}

export interface ItemCashValuation {
  fairEgp: number;
  fairUsdt: number;
  rate100mEgp: number;
  isCustomEgp: boolean;
  isCustomUsdt: boolean;
  isCustom: boolean;
}

export function resolveItemCashValuation(
  item: CatalogItem,
  mode: "physical" | "perm",
  kitsuneBfv: number,
  anchorEgp: number,
  usdtToEgp: number
): ItemCashValuation {
  const bfvVal = itemValueForMode(item, mode);
  const base = computeCashValuation(bfvVal, kitsuneBfv, anchorEgp, usdtToEgp);
  const usePerm = mode === "perm" && !isSpecialCatalogItem(item);

  const rawEgp = usePerm ? item.custom_perm_egp : item.custom_egp;
  const rawUsdt = usePerm ? item.custom_perm_usdt : item.custom_usdt;
  const customEgp = rawEgp != null && Number.isFinite(Number(rawEgp)) && Number(rawEgp) > 0 ? Number(rawEgp) : null;
  const customUsdt = rawUsdt != null && Number.isFinite(Number(rawUsdt)) && Number(rawUsdt) > 0 ? Number(rawUsdt) : null;

  let fairEgp = base.fairEgp;
  let fairUsdt = base.fairUsdt;

  if (customEgp !== null) {
    fairEgp = customEgp;
    fairUsdt = customUsdt !== null ? customUsdt : usdtToEgp > 0 ? customEgp / usdtToEgp : base.fairUsdt;
  } else if (customUsdt !== null) {
    fairUsdt = customUsdt;
    fairEgp = usdtToEgp > 0 ? customUsdt * usdtToEgp : base.fairEgp;
  }

  return {
    fairEgp,
    fairUsdt,
    rate100mEgp: base.rate100mEgp,
    isCustomEgp: customEgp !== null,
    isCustomUsdt: customUsdt !== null,
    isCustom: customEgp !== null || customUsdt !== null,
  };
}

export function computeBagCashTotals(
  entries: BagEntry[],
  catalogMap: Map<string, CatalogItem>,
  kitsuneBfv: number,
  anchorEgp: number,
  usdtToEgp: number,
  fallbackMode: "physical" | "perm" = "physical"
): { fairEgp: number; fairUsdt: number; hasCustomPrice: boolean } {
  let fairEgp = 0;
  let fairUsdt = 0;
  let hasCustomPrice = false;

  for (const e of entries) {
    if (isIntentSlug(e.slug)) continue;
    const qty = Math.max(1, Number(e.qty) || 1);
    const it = catalogMap.get(e.slug);
    if (it) {
      const mode: "physical" | "perm" = e.mode === "perm" || fallbackMode === "perm" ? "perm" : "physical";
      const cv = resolveItemCashValuation(it, mode, kitsuneBfv, anchorEgp, usdtToEgp);
      fairEgp += cv.fairEgp * qty;
      fairUsdt += cv.fairUsdt * qty;
      if (cv.isCustom) hasCustomPrice = true;
    } else if ((e.unit_bfv ?? 0) > 0) {
      const cv = computeCashValuation((e.unit_bfv ?? 0) * qty, kitsuneBfv, anchorEgp, usdtToEgp);
      fairEgp += cv.fairEgp;
      fairUsdt += cv.fairUsdt;
    }
  }

  return { fairEgp, fairUsdt, hasCustomPrice };
}

export function itemValueForMode(item: CatalogItem, mode: "physical" | "perm"): number {
  const isPassOrLimited =
    item.category === "Gamepasses" ||
    item.category === "Limiteds" ||
    item.category === "Skins" ||
    item.rarity === "Gamepass" ||
    item.rarity === "Limited";
  if (mode === "perm" && !isPassOrLimited) {
    return item.perm_value > 0 ? item.perm_value : 0;
  }
  return item.physical_value;
}

export function isSpecialCatalogItem(item: CatalogItem): boolean {
  return (
    item.category === "Limiteds" ||
    item.category === "Skins" ||
    item.category === "Gamepasses" ||
    item.rarity === "Limited" ||
    item.rarity === "Gamepass"
  );
}

export function computeBeliCheck(
  sideA: BagEntry[],
  sideB: BagEntry[],
  catalogMap: Map<string, CatalogItem>,
  mode: "physical" | "perm" = "physical"
): { beliDiffPct: number; limitPct: number; beliOk: boolean } {
  if (mode === "perm") {
    return { beliDiffPct: 0, limitPct: 100, beliOk: true };
  }
  let beliA = 0;
  let beliB = 0;
  let hasSpecial = false;

  for (const e of sideA) {
    if (isIntentSlug(e.slug)) continue;
    const it = catalogMap.get(e.slug);
    if (!it) continue;
    if (isSpecialCatalogItem(it)) hasSpecial = true;
    beliA += (it.beli_price || 0) * Math.max(1, e.qty);
  }
  for (const e of sideB) {
    if (isIntentSlug(e.slug)) continue;
    const it = catalogMap.get(e.slug);
    if (!it) continue;
    if (isSpecialCatalogItem(it)) hasSpecial = true;
    beliB += (it.beli_price || 0) * Math.max(1, e.qty);
  }
  const limitPct = hasSpecial ? 100 : 40;
  const maxB = Math.max(beliA, beliB);
  if (maxB <= 0) {
    return { beliDiffPct: 0, limitPct, beliOk: true };
  }
  const beliDiffPct = (Math.abs(beliA - beliB) / maxB) * 100;
  return { beliDiffPct, limitPct, beliOk: beliDiffPct <= limitPct + 0.05 };
}

export function evaluateListingForMyBag(
  listing: MarketListingRow,
  myBagCounts: Map<string, number>
): { status: "CAN_DO_NOW" | "NEAR_MATCH" | "SHORT"; missingNames: string[]; profitBfv: number; profitPct: number } {
  const missingNames: string[] = [];
  let missingCount = 0;
  const fruitReqs = (listing.wanting_json ?? []).filter((req) => !isIntentSlug(req.slug));
  for (const req of fruitReqs) {
    const owned = myBagCounts.get(req.slug) ?? 0;
    const need = Math.max(1, req.qty);
    if (owned < need) {
      missingCount += need - owned;
      missingNames.push(`${need - owned}x ${req.name}`);
    }
  }
  const status =
    fruitReqs.length > 0 && missingCount === 0
      ? "CAN_DO_NOW"
      : fruitReqs.length > 0 && missingCount === 1
      ? "NEAR_MATCH"
      : "SHORT";
  const profitBfv = (listing.offering_bfv || 0) - (listing.wanting_bfv || 0);
  const base = Math.max(1, listing.wanting_bfv || 0);
  const profitPct = listing.wanting_bfv > 0 ? (profitBfv / base) * 100 : 0;
  return { status, missingNames, profitBfv, profitPct };
}

export function checkSuspiciousLinks(text: string): { hasLink: boolean; suspiciousDomains: string[] } {
  const urlRx = /https?:\/\/([^\s/$.?#].[^\s]*)/gi;
  const suspiciousDomains: string[] = [];
  let hasLink = false;
  let m: RegExpExecArray | null;
  while ((m = urlRx.exec(text)) !== null) {
    hasLink = true;
    const host = (m[1] || "").split("/")[0].toLowerCase().replace(/^www\./, "");
    const safeHosts = new Set(["roblox.com", "web.roblox.com", "bloxfruitsvalues.com"]);
    if (!safeHosts.has(host)) {
      suspiciousDomains.push(host);
    }
  }
  return { hasLink, suspiciousDomains };
}

export function trendColorClass(trend: string): string {
  const low = (trend || "").toLowerCase();
  if (low === "overpaid" || low === "doing well" || low === "recovering") return "badge-hot";
  if (low === "declining" || low === "lowering" || low === "underpaid") return "badge-warn";
  return "badge-neutral";
}

export type TradeVerdict =
  | "BIG_WIN"
  | "WIN"
  | "SMALL_WIN"
  | "FAIR"
  | "SMALL_LOSS"
  | "LOSS"
  | "BIG_LOSS";

export interface TradeEvaluation {
  giveBfv: number;
  getBfv: number;
  diffBfv: number;
  diffPct: number;
  verdict: TradeVerdict;
  giveDemand: number;
  getDemand: number;
  giveEgp: number;
  getEgp: number;
  diffEgp: number;
  giveUsdt: number;
  getUsdt: number;
  diffUsdt: number;
}

export interface BeliFillerSuggestion {
  item: CatalogItem;
  beliPrice: number;
  physicalValue: number;
  coversGap: boolean;
}

export interface MixedBeliCheckResult {
  beliGive: number;
  beliGet: number;
  beliDiffPct: number;
  limitPct: number;
  beliOk: boolean;
  bypassReason: "perm_or_special" | null;
  lowerSide: "give" | "get" | null;
  minBeliNeeded: number;
  suggestedFillers: BeliFillerSuggestion[];
}

export function evaluateTradeWFL(
  youGive: CalcSlotItem[],
  youGet: CalcSlotItem[],
  catalogMap: Map<string, CatalogItem>,
  kitsuneBfv: number,
  anchorEgp: number,
  usdtToEgp: number
): TradeEvaluation {
  let giveBfv = 0;
  let getBfv = 0;
  let giveEgp = 0;
  let getEgp = 0;
  let giveUsdt = 0;
  let getUsdt = 0;
  let giveDemandSum = 0;
  let giveUnits = 0;
  let getDemandSum = 0;
  let getUnits = 0;

  for (const slot of youGive) {
    if (isIntentSlug(slot.slug)) continue;
    const it = catalogMap.get(slot.slug);
    if (!it) continue;
    const qty = Math.max(1, Number(slot.qty) || 1);
    giveBfv += itemValueForMode(it, slot.mode) * qty;
    const cv = resolveItemCashValuation(it, slot.mode, kitsuneBfv, anchorEgp, usdtToEgp);
    giveEgp += cv.fairEgp * qty;
    giveUsdt += cv.fairUsdt * qty;
    const dem = slot.mode === "perm" && (it.perm_demand ?? 0) > 0 ? it.perm_demand! : it.demand;
    giveDemandSum += (dem || 0) * qty;
    giveUnits += qty;
  }

  for (const slot of youGet) {
    if (isIntentSlug(slot.slug)) continue;
    const it = catalogMap.get(slot.slug);
    if (!it) continue;
    const qty = Math.max(1, Number(slot.qty) || 1);
    getBfv += itemValueForMode(it, slot.mode) * qty;
    const cv = resolveItemCashValuation(it, slot.mode, kitsuneBfv, anchorEgp, usdtToEgp);
    getEgp += cv.fairEgp * qty;
    getUsdt += cv.fairUsdt * qty;
    const dem = slot.mode === "perm" && (it.perm_demand ?? 0) > 0 ? it.perm_demand! : it.demand;
    getDemandSum += (dem || 0) * qty;
    getUnits += qty;
  }

  const diffBfv = getBfv - giveBfv;
  const diffPct =
    giveBfv > 0
      ? (diffBfv / giveBfv) * 100
      : getBfv > 0
      ? 100
      : 0;

  let verdict: TradeVerdict = "FAIR";
  if (diffPct > 25) verdict = "BIG_WIN";
  else if (diffPct > 10) verdict = "WIN";
  else if (diffPct > 5) verdict = "SMALL_WIN";
  else if (diffPct >= -5) verdict = "FAIR";
  else if (diffPct >= -10) verdict = "SMALL_LOSS";
  else if (diffPct >= -25) verdict = "LOSS";
  else verdict = "BIG_LOSS";

  return {
    giveBfv,
    getBfv,
    diffBfv,
    diffPct,
    verdict,
    giveDemand: giveUnits > 0 ? giveDemandSum / giveUnits : 0,
    getDemand: getUnits > 0 ? getDemandSum / getUnits : 0,
    giveEgp,
    getEgp,
    diffEgp: getEgp - giveEgp,
    giveUsdt,
    getUsdt,
    diffUsdt: getUsdt - giveUsdt,
  };
}

export function computeMixedBeliCheckAndFiller(
  youGive: CalcSlotItem[],
  youGet: CalcSlotItem[],
  catalogMap: Map<string, CatalogItem>
): MixedBeliCheckResult {
  let beliGive = 0;
  let beliGet = 0;
  let bypass = false;

  for (const slot of youGive) {
    if (isIntentSlug(slot.slug)) continue;
    const it = catalogMap.get(slot.slug);
    if (!it) continue;
    const qty = Math.max(1, Number(slot.qty) || 1);
    if (slot.mode === "perm" || isSpecialCatalogItem(it)) {
      bypass = true;
    } else {
      beliGive += (it.beli_price || 0) * qty;
    }
  }

  for (const slot of youGet) {
    if (isIntentSlug(slot.slug)) continue;
    const it = catalogMap.get(slot.slug);
    if (!it) continue;
    const qty = Math.max(1, Number(slot.qty) || 1);
    if (slot.mode === "perm" || isSpecialCatalogItem(it)) {
      bypass = true;
    } else {
      beliGet += (it.beli_price || 0) * qty;
    }
  }

  if (bypass) {
    return {
      beliGive,
      beliGet,
      beliDiffPct: 0,
      limitPct: 100,
      beliOk: true,
      bypassReason: "perm_or_special",
      lowerSide: null,
      minBeliNeeded: 0,
      suggestedFillers: [],
    };
  }

  const maxBeli = Math.max(beliGive, beliGet);
  const minBeli = Math.min(beliGive, beliGet);
  if (maxBeli <= 0) {
    return {
      beliGive,
      beliGet,
      beliDiffPct: 0,
      limitPct: 40,
      beliOk: true,
      bypassReason: null,
      lowerSide: null,
      minBeliNeeded: 0,
      suggestedFillers: [],
    };
  }

  const beliDiffPct = ((maxBeli - minBeli) / maxBeli) * 100;
  const beliOk = beliDiffPct <= 40 + 0.05;
  const lowerSide: "give" | "get" | null =
    beliGive < beliGet ? "give" : beliGet < beliGive ? "get" : null;

  if (beliOk || !lowerSide) {
    return {
      beliGive,
      beliGet,
      beliDiffPct,
      limitPct: 40,
      beliOk: true,
      bypassReason: null,
      lowerSide: null,
      minBeliNeeded: 0,
      suggestedFillers: [],
    };
  }

  const minBeliNeeded = Math.max(1, Math.ceil(maxBeli * 0.6 - minBeli));
  const physicalFruits = Array.from(catalogMap.values()).filter(
    (it) =>
      it.category === "Fruits" &&
      !isSpecialCatalogItem(it) &&
      (it.beli_price || 0) > 0
  );

  // Cheapest physical fruits that individually cover minBeliNeeded (lowest BFV sacrifice first)
  const fullCovers = physicalFruits
    .filter((it) => it.beli_price >= minBeliNeeded)
    .sort(
      (a, b) =>
        a.physical_value - b.physical_value ||
        a.beli_price - b.beli_price ||
        a.name.localeCompare(b.name)
    );

  const chosen: BeliFillerSuggestion[] = [];
  const usedSlugs = new Set<string>();
  for (const it of fullCovers.slice(0, 3)) {
    chosen.push({
      item: it,
      beliPrice: it.beli_price,
      physicalValue: it.physical_value,
      coversGap: true,
    });
    usedSlugs.add(it.slug);
  }

  // Fallback if fewer than 3 single fruits cover the entire gap: pick highest-Beli low-value fruits
  if (chosen.length < 3) {
    const partials = physicalFruits
      .filter((it) => !usedSlugs.has(it.slug))
      .sort(
        (a, b) =>
          b.beli_price - a.beli_price ||
          a.physical_value - b.physical_value ||
          a.name.localeCompare(b.name)
      );
    for (const it of partials) {
      chosen.push({
        item: it,
        beliPrice: it.beli_price,
        physicalValue: it.physical_value,
        coversGap: it.beli_price >= minBeliNeeded,
      });
      if (chosen.length >= 3) break;
    }
  }

  return {
    beliGive,
    beliGet,
    beliDiffPct,
    limitPct: 40,
    beliOk: false,
    bypassReason: null,
    lowerSide,
    minBeliNeeded,
    suggestedFillers: chosen,
  };
}
