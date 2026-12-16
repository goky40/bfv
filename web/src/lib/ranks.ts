export type RspsBadgeKind = "crown" | "dollar" | "info" | "chalice";

export interface RspsRankPreset {
  key: string;
  label: string;
  labelAr: string;
  kind: RspsBadgeKind;
  letter?: string;
  color: string;
  defaultTitle: string;
}

export const RSPS_RANK_PRESETS: RspsRankPreset[] = [
  { key: "owner", label: "Owner (Orange Crown O)", labelAr: "المالك Owner (تاج برتقالي O)", kind: "crown", letter: "O", color: "#ff8c1a", defaultTitle: "Owner" },
  { key: "co_owner", label: "Co-Owner (Purple Crown C)", labelAr: "شريك المالك Co-Owner (تاج بنفسجي C)", kind: "crown", letter: "C", color: "#e13bff", defaultTitle: "Co-Owner" },
  { key: "developer", label: "Developer (Red Crown D)", labelAr: "مطوّر Developer (تاج أحمر D)", kind: "crown", letter: "D", color: "#ff2424", defaultTitle: "Developer" },
  { key: "web_dev", label: "Web Developer (Cyan Crown W)", labelAr: "مطوّر ويب Web Dev (تاج سماوي W)", kind: "crown", letter: "W", color: "#19e3ff", defaultTitle: "Web Developer" },
  { key: "graphic_designer", label: "Graphic Designer (Green Crown G)", labelAr: "مصمم جرافيك (تاج أخضر داكن G)", kind: "crown", letter: "G", color: "#1a8a2e", defaultTitle: "Graphic Designer" },
  { key: "admin", label: "Admin (Gold Crown A)", labelAr: "أدمن Admin (تاج ذهبي A)", kind: "crown", letter: "A", color: "#ffd000", defaultTitle: "Admin" },
  { key: "mod", label: "Mod (Silver Crown M)", labelAr: "مشرف Mod (تاج فضي M)", kind: "crown", letter: "M", color: "#b8c2cc", defaultTitle: "Moderator" },
  { key: "forum_mod", label: "Forum Mod (Neon Green Crown F)", labelAr: "مشرف المنتدى (تاج أخضر نيون F)", kind: "crown", letter: "F", color: "#22ff22", defaultTitle: "Forum Mod" },
  { key: "price_mod", label: "Price Mod (Amber Crown P)", labelAr: "مشرف أسعار Price Mod (تاج P)", kind: "crown", letter: "P", color: "#ffb74d", defaultTitle: "Price Mod" },
  { key: "support", label: "Support (Blue Info i)", labelAr: "دعم فني Support (علامة i زرقاء)", kind: "info", color: "#2f7ce6", defaultTitle: "Support" },
  { key: "donor_1", label: "Donor 1 (Gold $)", labelAr: "داعم 1 Donor (علامة $ ذهبية)", kind: "dollar", color: "#d4a017", defaultTitle: "Donor" },
  { key: "donor_2", label: "Donor 2 (Green $)", labelAr: "داعم 2 Donor (علامة $ خضراء)", kind: "dollar", color: "#18c94b", defaultTitle: "Donor II" },
  { key: "donor_3", label: "Donor 3 (Blue $ - Super Donator)", labelAr: "داعم 3 Super Donator ($ زرقاء)", kind: "dollar", color: "#1d85d6", defaultTitle: "Super Donator" },
  { key: "donor_4", label: "Donor 4 (Red $)", labelAr: "داعم 4 Donor (علامة $ حمراء)", kind: "dollar", color: "#ff1f1f", defaultTitle: "Extreme Donor" },
  { key: "chalice", label: "Legend (Purple Fire Chalice)", labelAr: "أسطورة Legend (كأس النار البنفسجي)", kind: "chalice", color: "#7873f5", defaultTitle: "Legend" },
];

const RANK_MAP = new Map<string, RspsRankPreset>(RSPS_RANK_PRESETS.map((r) => [r.key, r]));

export interface ResolvedUserRankStyle {
  badgeKey: string;
  preset: RspsRankPreset | null;
  color: string;
  glow: boolean;
  title: string;
}

export function getRankPreset(key?: string | null): RspsRankPreset | null {
  const clean = String(key || "").trim().toLowerCase();
  return clean ? RANK_MAP.get(clean) ?? null : null;
}

export function resolveUserRankStyle(input: {
  site_role?: string | null;
  rank_badge?: string | null;
  name_color?: string | null;
  name_glow?: boolean | null;
  rank_title?: string | null;
} | null | undefined): ResolvedUserRankStyle {
  if (!input) {
    return { badgeKey: "", preset: null, color: "", glow: false, title: "" };
  }
  const explicitBadge = String(input.rank_badge || "").trim().toLowerCase();
  const fallbackBadge =
    explicitBadge ||
    (input.site_role === "admin"
      ? "admin"
      : input.site_role === "mod"
      ? "mod"
      : input.site_role === "price_mod"
      ? "price_mod"
      : "");
  const preset = getRankPreset(fallbackBadge);
  const rawColor = String(input.name_color || "").trim();
  const color = /^#[0-9a-fA-F]{6}$/.test(rawColor) ? rawColor : preset?.color ?? "";
  const glow = input.name_glow !== false && Boolean(color);
  const title = String(input.rank_title || "").trim() || preset?.defaultTitle || "";
  return {
    badgeKey: preset?.key || "",
    preset,
    color,
    glow,
    title,
  };
}
