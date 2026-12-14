import { Lang } from "./types";

const MANUAL_LANG_KEY = "bfv_hub_lang";
const GEO_LANG_KEY = "bfv_geo_lang";
const GEO_SESSION_KEY = "bfv_geo_checked";

export const ARAB_COUNTRY_CODES = new Set([
  "EG",
  "SA",
  "AE",
  "KW",
  "QA",
  "BH",
  "OM",
  "JO",
  "LB",
  "SY",
  "IQ",
  "YE",
  "PS",
  "SD",
  "LY",
  "TN",
  "DZ",
  "MA",
  "MR",
  "SO",
  "DJ",
  "KM",
]);

const ARAB_TIMEZONES = new Set([
  "Africa/Cairo",
  "Asia/Riyadh",
  "Asia/Dubai",
  "Asia/Kuwait",
  "Asia/Qatar",
  "Asia/Bahrain",
  "Asia/Muscat",
  "Asia/Amman",
  "Asia/Beirut",
  "Asia/Damascus",
  "Asia/Baghdad",
  "Asia/Aden",
  "Asia/Gaza",
  "Asia/Hebron",
  "Africa/Khartoum",
  "Africa/Tripoli",
  "Africa/Tunis",
  "Africa/Algiers",
  "Africa/Casablanca",
  "Africa/El_Aaiun",
  "Africa/Nouakchott",
  "Africa/Mogadishu",
  "Africa/Djibouti",
  "Indian/Comoro",
]);

export function langForCountryCode(code: string | null | undefined): Lang {
  const upper = (code || "").trim().toUpperCase();
  return ARAB_COUNTRY_CODES.has(upper) ? "ar" : "en";
}

export function getSavedManualLang(): Lang | null {
  try {
    const v = localStorage.getItem(MANUAL_LANG_KEY);
    if (v === "ar" || v === "en") return v;
  } catch {
    // ignore storage restrictions
  }
  return null;
}

export function saveManualLang(lang: Lang): void {
  try {
    localStorage.setItem(MANUAL_LANG_KEY, lang);
  } catch {
    // ignore storage restrictions
  }
}

export function detectInitialLang(): Lang {
  const manual = getSavedManualLang();
  if (manual) return manual;

  try {
    const cachedGeo = localStorage.getItem(GEO_LANG_KEY);
    if (cachedGeo === "ar" || cachedGeo === "en") return cachedGeo;
  } catch {
    // ignore
  }

  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz && ARAB_TIMEZONES.has(tz)) return "ar";
  } catch {
    // ignore
  }

  try {
    const langs =
      navigator.languages && navigator.languages.length > 0
        ? navigator.languages
        : [navigator.language || ""];
    for (const tag of langs) {
      const low = String(tag || "").trim().toLowerCase();
      if (!low) continue;
      if (low === "ar" || low.startsWith("ar-") || low.startsWith("ar_")) {
        return "ar";
      }
      const parts = low.split(/[-_]/);
      const region = parts[parts.length - 1]?.toUpperCase();
      if (region && ARAB_COUNTRY_CODES.has(region)) {
        return "ar";
      }
    }
  } catch {
    // ignore
  }

  return "en";
}

export async function detectCountryLangAsync(): Promise<Lang | null> {
  if (getSavedManualLang()) return null;

  try {
    if (sessionStorage.getItem(GEO_SESSION_KEY) === "1") {
      const cached = localStorage.getItem(GEO_LANG_KEY);
      return cached === "ar" || cached === "en" ? cached : null;
    }
  } catch {
    // ignore
  }

  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), 2500);
  try {
    const resp = await fetch("https://api.country.is/", {
      method: "GET",
      signal: ctrl.signal,
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as { country?: string };
    const code = (data?.country || "").trim().toUpperCase();
    if (!code || code.length !== 2) return null;
    const detected = langForCountryCode(code);
    try {
      localStorage.setItem(GEO_LANG_KEY, detected);
      sessionStorage.setItem(GEO_SESSION_KEY, "1");
    } catch {
      // ignore
    }
    return detected;
  } catch {
    return null;
  } finally {
    window.clearTimeout(timer);
  }
}
