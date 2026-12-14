export type Lang = "en" | "ar";

export interface CatalogItem {
  slug: string;
  name: string;
  arabic_name: string;
  category: string;
  rarity: string;
  physical_value: number;
  perm_value: number;
  beli_price: number;
  demand: number;
  trend: string;
  updated_at?: string;
}

export interface BagEntry {
  slug: string;
  name: string;
  category?: string;
  qty: number;
  unit_bfv?: number;
  demand?: number;
  trend?: string;
}

export interface ProfileRow {
  id: string;
  display_name: string;
  avatar_url: string;
  roblox_user_id: string | null;
  roblox_username: string;
  roblox_verified: boolean;
  is_seller: boolean;
  seller_tier: "member" | "verified_bag" | "trusted_seller" | "flagged";
  seller_bio: string;
  cash_sell_enabled: boolean;
  cash_rate_100m_egp: number | null;
  cash_rate_100m_usdt: number | null;
  default_anchor_egp: number;
  default_usdt_egp: number;
  verified_trades_count: number;
  desktop_verified: boolean;
  trust_score: number;
  report_count: number;
  is_banned: boolean;
  ban_reason: string;
  updated_at?: string;
}

export interface BagSnapshotRow {
  user_id: string;
  items_json: BagEntry[];
  total_bfv: number;
  top4_bfv: number;
  source: "desktop_sync" | "manual";
  desktop_verified: boolean;
  synced_at: string;
}

export interface MarketListingRow {
  id: number;
  seller_id: string;
  listing_type: "trade" | "cash_sell" | "cash_buy";
  mode: "physical" | "perm";
  offering_json: BagEntry[];
  wanting_json: BagEntry[];
  offering_bfv: number;
  wanting_bfv: number;
  cash_price_egp: number | null;
  cash_price_usdt: number | null;
  beli_ok: boolean;
  notes: string;
  status: "active" | "completed" | "cancelled";
  created_at: string;
}

export interface ChatMessageRow {
  id: number;
  room_key: string;
  sender_id: string;
  body: string;
  offer_card_json?: {
    offering_text: string;
    wanting_text: string;
    offering_bfv: number;
    wanting_bfv: number;
    beli_ok: boolean;
    mode: string;
  } | null;
  created_at: string;
}

export interface ScammerBlacklistRow {
  roblox_user_id: string;
  roblox_username: string;
  reason: string;
  banned_at: string;
}

export interface ScamReportRow {
  id: number;
  reporter_id: string;
  accused_id: string;
  listing_id: number | null;
  room_key: string;
  reason: string;
  details: string;
  evidence_urls: string[];
  status: "pending" | "under_review" | "ban_applied" | "dismissed";
  created_at: string;
}
