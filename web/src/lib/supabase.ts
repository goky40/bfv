import { createClient, Session } from "@supabase/supabase-js";

const DEFAULT_SUPABASE_URL = "https://rmwvzgikfcelwdgbvsmg.supabase.co";
const DEFAULT_SUPABASE_PUBLISHABLE_KEY = "sb_publishable_ScaUNbo0WPbOB0kTEWtiQQ_te-pAwsZ";

export const SUPABASE_URL = import.meta.env.VITE_SUPABASE_URL || DEFAULT_SUPABASE_URL;
export const SUPABASE_KEY = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY || DEFAULT_SUPABASE_PUBLISHABLE_KEY;

export const supabase = createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: {
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: true,
  },
});

export async function getBrowserSoftSignal(): Promise<string> {
  const storageKey = "bfv_hub_client_id";
  let clientUuid = "";
  try {
    clientUuid = localStorage.getItem(storageKey) || "";
    if (!clientUuid) {
      clientUuid = crypto.randomUUID();
      localStorage.setItem(storageKey, clientUuid);
    }
  } catch {
    clientUuid = "ephemeral";
  }

  const raw = [
    clientUuid,
    navigator.userAgent || "",
    navigator.language || "",
    Intl.DateTimeFormat().resolvedOptions().timeZone || "",
    `${screen.width}x${screen.height}x${screen.colorDepth}`,
    String(navigator.hardwareConcurrency || 0),
  ].join("|");

  const bytes = new TextEncoder().encode(raw);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export async function callHubApi<T = Record<string, unknown>>(
  action: string,
  payload: Record<string, unknown> = {},
  session: Session | null = null
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    apikey: SUPABASE_KEY,
  };
  if (session?.access_token) {
    headers.Authorization = `Bearer ${session.access_token}`;
  }
  const resp = await fetch(`${SUPABASE_URL}/functions/v1/hub-api`, {
    method: "POST",
    headers,
    body: JSON.stringify({ action, ...payload }),
  });
  const data = await resp.json();
  if (!resp.ok && !data?.banned) {
    throw new Error(String(data?.error || `HTTP ${resp.status}`));
  }
  return data as T;
}
