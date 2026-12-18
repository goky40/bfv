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
  icon_url?: string;
  updated_at?: string;
  robux_price?: number;
  perm_demand?: number;
  value_min?: number;
  value_max?: number;
  value_7d_ago?: number;
  valuation_status?: string;
  interest_count?: number;
  custom_egp?: number | null;
  custom_usdt?: number | null;
  custom_perm_egp?: number | null;
  custom_perm_usdt?: number | null;
}

export interface BagEntry {
  slug: string;
  name: string;
  category?: string;
  qty: number;
  unit_bfv?: number;
  demand?: number;
  trend?: string;
  mode?: "physical" | "perm";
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
  wallet_egp: number;
  wallet_usdt: number;
  site_role?: "member" | "mod" | "price_mod" | "admin";
  rank_badge?: string;
  name_color?: string;
  name_glow?: boolean;
  rank_title?: string;
  dm_policy?: "everyone" | "friends" | "closed";
  is_banned: boolean;
  ban_reason: string;
  updated_at?: string;
}

export interface FriendshipRow {
  id: number;
  requester_id: string;
  addressee_id: string;
  status: "pending" | "accepted" | "blocked";
  created_at?: string;
  updated_at?: string;
}

export interface NotificationRow {
  id: number;
  recipient_id: string;
  sender_id?: string | null;
  kind:
    | "friend_request"
    | "friend_accept"
    | "dm"
    | "broadcast"
    | "system"
    | "trade_offer"
    | "trade_accept"
    | "stock_alert";
  title: string;
  body: string;
  room_key: string;
  is_read: boolean;
  created_at: string;
}

export interface DeviceEntry {
  id: number;
  device_code: string;
  device_label: string;
  platform_kind: "pc" | "mobile" | "desktop_app";
  signal_type: "desktop_hmac" | "web_fp";
  is_trusted: boolean;
  last_seen_at: string;
}

export interface AppReleaseRow {
  id: number;
  version: string;
  min_required_version: string;
  download_url: string;
  changelog: string;
  is_latest: boolean;
  published_at: string;
}

export interface WalletTxRow {
  id: number;
  user_id: string;
  delta_egp: number;
  delta_usdt: number;
  note: string;
  created_at: string;
}

export interface AdminMemberRow {
  id: string;
  display_name: string;
  email_normalized: string;
  site_role?: "member" | "mod" | "price_mod" | "admin";
  rank_badge?: string;
  name_color?: string;
  name_glow?: boolean;
  rank_title?: string;
  roblox_user_id: string | null;
  roblox_username: string;
  roblox_verified: boolean;
  desktop_verified: boolean;
  seller_tier: string;
  trust_score: number;
  report_count: number;
  wallet_egp: number;
  wallet_usdt: number;
  is_banned: boolean;
  ban_reason: string;
  bag_total_bfv: number;
  bag_items_count: number;
  devices: DeviceEntry[];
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

export interface PriceChangeRequestRow {
  id: number;
  slug: string;
  item_name: string;
  requester_id: string;
  requester_name: string;
  requester_role?: string;
  requester_rank_badge?: string;
  requester_name_color?: string;
  requester_name_glow?: boolean;
  requester_rank_title?: string;
  requester_email?: string;
  requester_roblox?: string;
  old_physical: number;
  old_perm: number;
  old_demand: number;
  old_trend: string;
  new_physical: number;
  new_perm: number;
  new_demand: number;
  new_trend: string;
  new_icon_url?: string | null;
  request_kind?: "cash_price" | "bfv_value";
  old_egp?: number | null;
  old_usdt?: number | null;
  old_perm_egp?: number | null;
  old_perm_usdt?: number | null;
  new_egp?: number | null;
  new_usdt?: number | null;
  new_perm_egp?: number | null;
  new_perm_usdt?: number | null;
  reason: string;
  status: "pending" | "approved" | "rejected";
  review_note?: string;
  created_at: string;
  reviewed_at?: string | null;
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
  open_to_offers?: boolean;
  not_looking_for?: string[];
  bag_verified?: boolean;
  offers_count?: number;
  expires_at?: string | null;
  updated_at?: string;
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
  read_at?: string | null;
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

export interface StockRawItem {
  slug: string;
  name: string;
  beli_price: number;
  robux_price?: number;
}

export interface StockSnapshotRow {
  id: number;
  stock_type: "normal" | "mirage";
  item_slugs: string[];
  raw_items: StockRawItem[];
  cycle_start: string | null;
  cycle_end: string | null;
  is_current: boolean;
  checked_at?: string | null;
  created_at: string;
}

export interface StockAlertRow {
  id: number;
  user_id: string;
  item_slug: string;
  notify_normal: boolean;
  notify_mirage: boolean;
  created_at: string;
}

export interface TradeOfferRow {
  id: number;
  listing_id: number;
  bidder_id: string;
  offered_json: BagEntry[];
  offered_bfv: number;
  cash_offer_egp: number | null;
  cash_offer_usdt: number | null;
  note: string;
  status: "pending" | "accepted" | "declined" | "withdrawn" | "completed";
  dm_room_key: string;
  seller_confirmed?: boolean;
  bidder_confirmed?: boolean;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SavedListingRow {
  user_id: string;
  listing_id: number;
  created_at: string;
}

export interface CatalogValueHistoryRow {
  id: number;
  item_slug: string;
  physical_value: number;
  perm_value: number;
  demand: number;
  trend: string;
  recorded_at: string;
}

export interface CalcSlotItem {
  slug: string;
  mode: "physical" | "perm";
  qty: number;
}
