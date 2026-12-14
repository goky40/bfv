import { BagEntry, Lang } from "./types";

export const INTENT_SLUG_PREFIX = "__intent:";

export type TradeIntentKey = "offers" | "upgrade" | "downgrade" | "overpay" | "adds";

export interface TradeIntentMeta {
  key: TradeIntentKey;
  slug: string;
  labelEn: string;
  labelAr: string;
  icon: string;
  toneClass: string;
}

export const TRADE_INTENTS: TradeIntentMeta[] = [
  {
    key: "offers",
    slug: "__intent:offers",
    labelEn: "Offers",
    labelAr: "عروض",
    icon: "🤝",
    toneClass: "intent-gold",
  },
  {
    key: "upgrade",
    slug: "__intent:upgrade",
    labelEn: "Upgrade",
    labelAr: "ترقية (Upgrade)",
    icon: "⬆️",
    toneClass: "intent-blue",
  },
  {
    key: "downgrade",
    slug: "__intent:downgrade",
    labelEn: "Downgrade",
    labelAr: "تجزئة (Downgrade)",
    icon: "⬇️",
    toneClass: "intent-orange",
  },
  {
    key: "overpay",
    slug: "__intent:overpay",
    labelEn: "Overpay",
    labelAr: "أوفر باي (Overpay)",
    icon: "🔥",
    toneClass: "intent-purple",
  },
  {
    key: "adds",
    slug: "__intent:adds",
    labelEn: "Adds",
    labelAr: "إضافات (Adds)",
    icon: "➕",
    toneClass: "intent-green",
  },
];

const INTENT_BY_SLUG = new Map<string, TradeIntentMeta>(
  TRADE_INTENTS.map((item) => [item.slug, item])
);

export function isIntentSlug(slug: string | null | undefined): boolean {
  return Boolean(slug && slug.startsWith(INTENT_SLUG_PREFIX));
}

export function getTradeIntent(slug: string | null | undefined): TradeIntentMeta | undefined {
  if (!slug) return undefined;
  return INTENT_BY_SLUG.get(slug);
}

export function intentLabel(meta: TradeIntentMeta, lang: Lang): string {
  return lang === "ar" ? meta.labelAr : meta.labelEn;
}

export function intentToBagEntry(meta: TradeIntentMeta): BagEntry {
  return {
    slug: meta.slug,
    name: meta.labelEn,
    category: "Intent",
    qty: 1,
    unit_bfv: 0,
    mode: "physical",
  };
}
