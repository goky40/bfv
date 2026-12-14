import { checkSuspiciousLinks } from "./bfvMath";

const WHITELISTED_HOSTS = new Set([
  "roblox.com",
  "www.roblox.com",
  "web.roblox.com",
  "bloxfruitsvalues.com",
  "www.bloxfruitsvalues.com",
]);

const KNOWN_SCAM_OR_SHORTENER_RX =
  /\b((?:robiox|r0blox|robox|rooblox|rob1ox|robl0x|roblox-trade[a-z0-9-]*|rbx-[a-z0-9-]*|rbxhub[a-z0-9-]*)\.[a-z]{2,12}|(?:discord\.gg|discord\.com\/invite|t\.me|bit\.ly|tinyurl\.com|is\.gd|rebrand\.ly|rb\.gy|cutt\.ly|shorturl\.at|ow\.ly|t\.co)(?:\/[^\s]*)?)/gi;

const NAKED_DOMAIN_RX =
  /\b([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.(?:com|net|org|io|gg|xyz|ru|tk|top|site|club|me|co|link|click|online|shop|vip|ly|gd|cc|pw|tv|info|biz|app|dev))(?=[/\s?#]|$)/gi;

export interface ScamLinkValidationResult {
  safe: boolean;
  blockedDomains: string[];
  reason: string;
}

function normalizeHost(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/^https?:\/\//, "")
    .split("/")[0]
    .split("?")[0]
    .split("#")[0]
    .split(":")[0]
    .replace(/\.+$/, "");
}

function isHostWhitelisted(host: string): boolean {
  const clean = normalizeHost(host);
  if (!clean) return true;
  return WHITELISTED_HOSTS.has(clean) || WHITELISTED_HOSTS.has(clean.replace(/^www\./, ""));
}

export function validateUserTextForScamLinks(text: string): ScamLinkValidationResult {
  const raw = String(text || "");
  if (!raw.trim()) {
    return { safe: true, blockedDomains: [], reason: "" };
  }

  const blocked = new Set<string>();

  // 1) Reuse bfvMath's explicit http(s):// scanner
  const { suspiciousDomains } = checkSuspiciousLinks(raw);
  for (const host of suspiciousDomains) {
    if (!isHostWhitelisted(host)) {
      blocked.add(normalizeHost(host));
    }
  }

  // 2) Detect phishing lookalikes, Discord invites, and URL shorteners without scheme
  let m: RegExpExecArray | null;
  KNOWN_SCAM_OR_SHORTENER_RX.lastIndex = 0;
  while ((m = KNOWN_SCAM_OR_SHORTENER_RX.exec(raw)) !== null) {
    const host = normalizeHost(m[1] || m[0]);
    if (host && !isHostWhitelisted(host)) {
      blocked.add(host);
    }
  }

  // 3) Detect naked domains (e.g. "trade-blox.xyz", "example.com/free")
  NAKED_DOMAIN_RX.lastIndex = 0;
  while ((m = NAKED_DOMAIN_RX.exec(raw)) !== null) {
    const host = normalizeHost(m[1] || m[0]);
    if (host && !isHostWhitelisted(host)) {
      blocked.add(host);
    }
  }

  const blockedDomains = Array.from(blocked);
  if (blockedDomains.length > 0) {
    return {
      safe: false,
      blockedDomains,
      reason: `External or suspicious domains blocked: ${blockedDomains.join(", ")}. Only official roblox.com & bloxfruitsvalues.com links are allowed.`,
    };
  }

  return {
    safe: true,
    blockedDomains: [],
    reason: "",
  };
}
