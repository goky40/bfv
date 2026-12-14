import { BagEntry, CatalogItem, MarketListingRow } from "./types";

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
    const it = catalogMap.get(e.slug);
    if (!it) continue;
    if (isSpecialCatalogItem(it)) hasSpecial = true;
    beliA += (it.beli_price || 0) * Math.max(1, e.qty);
  }
  for (const e of sideB) {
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
  for (const req of listing.wanting_json ?? []) {
    const owned = myBagCounts.get(req.slug) ?? 0;
    const need = Math.max(1, req.qty);
    if (owned < need) {
      missingCount += need - owned;
      missingNames.push(`${need - owned}x ${req.name}`);
    }
  }
  const status =
    listing.wanting_json?.length && missingCount === 0
      ? "CAN_DO_NOW"
      : missingCount === 1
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
