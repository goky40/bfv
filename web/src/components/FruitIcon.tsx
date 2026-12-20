import { useEffect, useMemo, useState } from "react";
import { t } from "../lib/i18n";
import { getRankPreset, resolveUserRankStyle, RspsBadgeKind } from "../lib/ranks";
import { Lang } from "../lib/types";

const KNOWN_PLACEHOLDER_HASH = "a1653fee76848028980835519727c777";

export function normalizeIconUrl(rawUrl?: string | null): string {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) return "";
  if (trimmed.includes(KNOWN_PLACEHOLDER_HASH)) return "";
  if (/bloxfruitsvalues\.com\/media\//i.test(trimmed)) return "";
  if (trimmed.startsWith("//")) return `https:${trimmed}`;
  if (/^(https?:|data:|blob:)/i.test(trimmed)) return trimmed;
  if (trimmed.startsWith("/")) return `./${trimmed.replace(/^\/+/, "")}`;
  if (trimmed.startsWith("./") || trimmed.startsWith("../")) return trimmed;
  return `./${trimmed}`;
}

export function FruitIcon({
  slug,
  name,
  iconUrl,
  size = 24,
}: {
  slug: string;
  name?: string;
  iconUrl?: string;
  size?: number;
}) {
  const cleanSlug = (slug || "").trim().toLowerCase();
  const strippedSlug = cleanSlug.replace(/-fruit$/, "");

  const candidates = useMemo(() => {
    const list: string[] = [];
    const seen = new Set<string>();
    const push = (val: string) => {
      if (val && !seen.has(val)) {
        seen.add(val);
        list.push(val);
      }
    };
    if (cleanSlug) push(`./icons/${cleanSlug}.png?v=2`);
    if (strippedSlug && strippedSlug !== cleanSlug) {
      push(`./icons/${strippedSlug}.png?v=2`);
    }
    const normProp = normalizeIconUrl(iconUrl);
    if (normProp) push(normProp);
    return list;
  }, [iconUrl, cleanSlug, strippedSlug]);

  const candidatesKey = candidates.join("|");
  const [attemptIdx, setAttemptIdx] = useState(0);

  useEffect(() => {
    setAttemptIdx(0);
  }, [candidatesKey]);

  const currentSrc = candidates[attemptIdx];
  const initials = ((name || cleanSlug || "?").trim().slice(0, 2) || "?").toUpperCase();

  if (!currentSrc) {
    return (
      <span
        title={name || slug}
        aria-label={name || slug}
        style={{
          width: size,
          height: size,
          borderRadius: 5,
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          flexShrink: 0,
          background: "#1c273b",
          border: "1px solid #30425f",
          color: "#f5c542",
          fontWeight: 800,
          fontSize: Math.max(9, Math.round(size * 0.42)),
          lineHeight: 1,
          verticalAlign: "middle",
        }}
      >
        {initials}
      </span>
    );
  }

  return (
    <img
      src={currentSrc}
      alt={name || slug}
      width={size}
      height={size}
      loading="lazy"
      style={{ borderRadius: 5, objectFit: "cover", verticalAlign: "middle", flexShrink: 0 }}
      onError={() => {
        setAttemptIdx((prev) => prev + 1);
      }}
    />
  );
}

function RspsPixelBadge({
  kind,
  color,
  letter,
  title,
  size = 17,
}: {
  kind: RspsBadgeKind;
  color: string;
  letter?: string;
  title?: string;
  size?: number;
}) {
  if (kind === "dollar") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 16 16"
        shapeRendering="crispEdges"
        aria-label={title || "Donor"}
        style={{ verticalAlign: "middle", marginInlineEnd: 4, flexShrink: 0, filter: `drop-shadow(0 0 3px ${color}88)` }}
      >
        <title>{title || "Donor"}</title>
        <rect x="7" y="1" width="2" height="14" fill="#0b0f17" />
        <rect x="4" y="3" width="8" height="2" fill="#0b0f17" />
        <rect x="3" y="4" width="3" height="4" fill="#0b0f17" />
        <rect x="4" y="7" width="8" height="2" fill="#0b0f17" />
        <rect x="10" y="8" width="3" height="4" fill="#0b0f17" />
        <rect x="4" y="11" width="8" height="2" fill="#0b0f17" />
        <rect x="7" y="2" width="2" height="12" fill={color} />
        <rect x="4" y="3" width="8" height="2" fill={color} />
        <rect x="4" y="5" width="2" height="2" fill={color} />
        <rect x="4" y="7" width="8" height="2" fill={color} />
        <rect x="10" y="9" width="2" height="2" fill={color} />
        <rect x="4" y="11" width="8" height="2" fill={color} />
        <rect x="5" y="3" width="6" height="1" fill="#ffffff55" />
      </svg>
    );
  }

  if (kind === "info") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 16 16"
        shapeRendering="crispEdges"
        aria-label={title || "Support"}
        style={{ verticalAlign: "middle", marginInlineEnd: 4, flexShrink: 0, filter: `drop-shadow(0 0 3px ${color}88)` }}
      >
        <title>{title || "Support"}</title>
        <rect x="4" y="2" width="8" height="12" fill={color} stroke="#0a0e16" strokeWidth="1" />
        <rect x="2" y="4" width="12" height="8" fill={color} />
        <rect x="7" y="4" width="2" height="2" fill="#ffffff" />
        <rect x="7" y="7" width="2" height="5" fill="#ffffff" />
      </svg>
    );
  }

  if (kind === "chalice") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 16 16"
        shapeRendering="crispEdges"
        aria-label={title || "Legend"}
        style={{ verticalAlign: "middle", marginInlineEnd: 4, flexShrink: 0, filter: `drop-shadow(0 0 4px ${color}88)` }}
      >
        <title>{title || "Legend"}</title>
        <rect x="7" y="1" width="2" height="3" fill="#ff7a29" />
        <rect x="6" y="3" width="4" height="3" fill="#ff4d1a" />
        <rect x="7" y="4" width="2" height="2" fill="#ffd166" />
        <rect x="3" y="6" width="10" height="4" fill={color} stroke="#141826" strokeWidth="1" />
        <rect x="5" y="10" width="6" height="2" fill={color} />
        <rect x="7" y="12" width="2" height="2" fill={color} />
        <rect x="4" y="14" width="8" height="1" fill="#c7c4ff" />
      </svg>
    );
  }

  // Pixel RSPS Crown with optional centered rank letter (O / C / D / W / G / A / M / F / P)
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      shapeRendering="crispEdges"
      aria-label={title || "Staff"}
      style={{ verticalAlign: "middle", marginInlineEnd: 4, flexShrink: 0, filter: `drop-shadow(0 0 4px ${color}99)` }}
    >
      <title>{title || "Staff"}</title>
      <path
        d="M2 13V4h2v2h2V4h1V2h2v2h1v2h2V4h2v9H2z"
        fill={color}
        stroke="#0b0f17"
        strokeWidth="1"
      />
      <rect x="2" y="12" width="12" height="2" fill="#0b0f17" opacity="0.35" />
      <rect x="3" y="5" width="1" height="1" fill="#ffffff99" />
      <rect x="12" y="5" width="1" height="1" fill="#ffffff99" />
      <rect x="7" y="3" width="2" height="1" fill="#ffffffaa" />
      {letter && (
        <text
          x="8"
          y="11"
          textAnchor="middle"
          fill="#0a0d14"
          fontSize="6.5"
          fontWeight="900"
          fontFamily="monospace"
        >
          {letter}
        </text>
      )}
    </svg>
  );
}

export function RoleCrown({
  role,
  lang,
  rankBadge,
  nameColor,
  rankTitle,
}: {
  role?: string;
  lang: Lang;
  rankBadge?: string | null;
  nameColor?: string | null;
  rankTitle?: string | null;
}) {
  const resolved = resolveUserRankStyle({
    site_role: role,
    rank_badge: rankBadge,
    name_color: nameColor,
    rank_title: rankTitle,
  });
  if (!resolved.preset) return null;
  const label =
    resolved.title ||
    (lang === "ar" ? resolved.preset.labelAr : resolved.preset.label) ||
    t(lang, role === "admin" ? "roleAdmin" : "roleMod");
  return (
    <RspsPixelBadge
      kind={resolved.preset.kind}
      color={resolved.color || resolved.preset.color}
      letter={resolved.preset.letter}
      title={label}
      size={17}
    />
  );
}

export function StyledUserName({
  name,
  profile,
  lang,
  showTitle = false,
}: {
  name: string;
  profile?: {
    site_role?: string | null;
    rank_badge?: string | null;
    name_color?: string | null;
    name_glow?: boolean | null;
    rank_title?: string | null;
  } | null;
  lang: Lang;
  showTitle?: boolean;
}) {
  const st = resolveUserRankStyle(profile);
  const preset = st.badgeKey ? getRankPreset(st.badgeKey) : null;
  const titleLabel = st.title;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 2, flexWrap: "wrap" }}>
      {preset && (
        <RspsPixelBadge
          kind={preset.kind}
          color={st.color || preset.color}
          letter={preset.letter}
          title={titleLabel || (lang === "ar" ? preset.labelAr : preset.label)}
          size={17}
        />
      )}
      <span
        title={titleLabel || undefined}
        style={{
          color: st.color || "inherit",
          textShadow: st.glow && st.color ? `0 0 8px ${st.color}88` : undefined,
          fontWeight: st.color ? 700 : undefined,
        }}
      >
        {name}
      </span>
      {showTitle && titleLabel && (
        <span
          className="badge badge-neutral"
          style={{
            marginInlineStart: 4,
            fontSize: "0.7rem",
            borderColor: st.color ? `${st.color}66` : undefined,
            color: st.color || undefined,
          }}
        >
          {titleLabel}
        </span>
      )}
    </span>
  );
}
