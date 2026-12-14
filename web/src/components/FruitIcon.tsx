import { t } from "../lib/i18n";
import { Lang } from "../lib/types";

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
  const src = iconUrl && iconUrl.trim() ? iconUrl.trim() : `./icons/${slug}.png?v=2`;
  return (
    <img
      src={src}
      alt={name || slug}
      width={size}
      height={size}
      loading="lazy"
      style={{ borderRadius: 5, objectFit: "cover", verticalAlign: "middle", flexShrink: 0 }}
      onError={(e) => {
        (e.currentTarget as HTMLImageElement).style.display = "none";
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
