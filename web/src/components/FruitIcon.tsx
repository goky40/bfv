import { useEffect, useMemo, useState } from "react";
import { t } from "../lib/i18n";
import { Lang } from "../lib/types";

const KNOWN_PLACEHOLDER_HASH = "a1653fee76848028980835519727c777";

export function normalizeIconUrl(rawUrl?: string | null): string {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) return "";
  if (trimmed.includes(KNOWN_PLACEHOLDER_HASH)) return "";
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
    const normProp = normalizeIconUrl(iconUrl);
    if (normProp) push(normProp);
    if (cleanSlug) push(`./icons/${cleanSlug}.png?v=2`);
    if (strippedSlug && strippedSlug !== cleanSlug) {
      push(`./icons/${strippedSlug}.png?v=2`);
    }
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

export function RoleCrown({ role, lang }: { role?: string; lang: Lang }) {
  if (role !== "admin" && role !== "mod") return null;
  const isAdm = role === "admin";
  const label = t(lang, isAdm ? "roleAdmin" : "roleMod");
  return (
    <img
      src={isAdm ? "./badges/crown_admin.png" : "./badges/crown_mod.png"}
      alt={label}
      title={label}
      width={18}
      height={18}
      style={{ verticalAlign: "middle", marginInlineEnd: 4, imageRendering: "pixelated", flexShrink: 0 }}
    />
  );
}
