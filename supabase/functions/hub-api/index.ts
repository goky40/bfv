import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "npm:@supabase/supabase-js@2";

const ALLOWED_ORIGINS = new Set([
  "https://goky40.github.io",
  "http://localhost:5173",
  "http://127.0.0.1:5173",
  "http://localhost:4173",
  "http://127.0.0.1:4173",
]);

function buildCorsHeaders(req: Request): Record<string, string> {
  const origin = (req.headers.get("origin") ?? "").trim();
  const base: Record<string, string> = {
    "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-bfv-sync-token",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Vary": "Origin",
  };
  if (origin && ALLOWED_ORIGINS.has(origin)) {
    base["Access-Control-Allow-Origin"] = origin;
  }
  return base;
}

function isOriginAllowed(req: Request): boolean {
  const origin = (req.headers.get("origin") ?? "").trim();
  if (!origin) return true; // Non-browser clients (Windows desktop app) do not send Origin
  return ALLOWED_ORIGINS.has(origin);
}

// Best-effort per-isolate sliding-window rate limiter
const rateBuckets = new Map<string, number[]>();

function checkRateLimit(key: string, maxRequests: number, windowMs: number): boolean {
  const now = Date.now();
  const cutoff = now - windowMs;
  const arr = (rateBuckets.get(key) ?? []).filter((t) => t > cutoff);
  if (arr.length >= maxRequests) {
    rateBuckets.set(key, arr);
    return false;
  }
  arr.push(now);
  rateBuckets.set(key, arr);
  if (rateBuckets.size > 2000) {
    for (const [k, v] of rateBuckets.entries()) {
      if (v.length === 0 || v[v.length - 1] <= cutoff) {
        rateBuckets.delete(k);
      }
    }
  }
  return true;
}

function jsonResp(req: Request, body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...buildCorsHeaders(req), "Content-Type": "application/json" },
  });
}

async function sha256Hex(raw: string): Promise<string> {
  const bytes = new TextEncoder().encode(raw);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function genRandomToken(prefix: string, bytesLen = 24): string {
  const arr = new Uint8Array(bytesLen);
  crypto.getRandomValues(arr);
  const hex = Array.from(arr)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return `${prefix}${hex}`;
}

Deno.serve(async (req: Request) => {
  if (!isOriginAllowed(req)) {
    return new Response(JSON.stringify({ ok: false, error: "Origin not allowed" }), {
      status: 403,
      headers: { "Content-Type": "application/json", "Vary": "Origin" },
    });
  }

  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: buildCorsHeaders(req) });
  }
  if (req.method !== "POST") {
    return jsonResp(req, { ok: false, error: "Method not allowed" }, 405);
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL") ?? "";
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  if (!supabaseUrl || !serviceKey) {
    return jsonResp(req, { ok: false, error: "Server configuration missing" }, 500);
  }

  const clientIp = (req.headers.get("x-forwarded-for") ?? "unknown").split(",")[0].trim();

  const admin = createClient(supabaseUrl, serviceKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  let payload: Record<string, unknown> = {};
  try {
    payload = (await req.json()) as Record<string, unknown>;
  } catch {
    return jsonResp(req, { ok: false, error: "Invalid JSON payload" }, 400);
  }

  const action = String(payload.action ?? "").trim();

  if (action === "sync_bag") {
    const syncToken = (req.headers.get("x-bfv-sync-token") ?? "").trim();
    if (!syncToken.startsWith("bfv_sync_")) {
      return jsonResp(req, { ok: false, error: "Missing or invalid x-bfv-sync-token" }, 401);
    }
    const tokenHash = await sha256Hex(syncToken);
    if (!checkRateLimit(`sync:${tokenHash.slice(0, 16)}`, 20, 60_000)) {
      return jsonResp(req, { ok: false, error: "Too many sync requests. Please wait a moment." }, 429);
    }

    const rawItems = Array.isArray(payload.items) ? payload.items : [];
    const machineSig = String(payload.desktop_machine_sig ?? "").trim();
    const deviceLabel = String(payload.device_label ?? "BFV Windows App").trim().slice(0, 60);

    const [{ data: catRows, error: catErr }, { data: relRows }] = await Promise.all([
      admin.from("catalog_items").select("slug, name, category, physical_value, perm_value, demand, trend"),
      admin.from("app_releases").select("version, download_url, changelog").eq("is_latest", true).limit(1),
    ]);
    if (catErr) {
      return jsonResp(req, { ok: false, error: catErr.message }, 500);
    }

    const catMap = new Map<string, Record<string, unknown>>();
    for (const r of catRows ?? []) {
      catMap.set(String(r.slug), r as Record<string, unknown>);
    }

    const sanitizedItems: Array<Record<string, unknown>> = [];
    const unitValues: number[] = [];
    let totalBfv = 0;

    for (const entry of rawItems.slice(0, 120)) {
      if (!entry || typeof entry !== "object") continue;
      const slug = String((entry as Record<string, unknown>).slug ?? "").trim().toLowerCase();
      const qty = Math.max(0, Math.min(999, Math.floor(Number((entry as Record<string, unknown>).qty ?? 0) || 0)));
      const cat = catMap.get(slug);
      if (!cat || qty <= 0) continue;
      const physVal = Number(cat.physical_value ?? 0) || 0;
      totalBfv += physVal * qty;
      for (let i = 0; i < Math.min(qty, 4); i++) {
        unitValues.push(physVal);
      }
      sanitizedItems.push({
        slug,
        name: String(cat.name ?? slug),
        category: String(cat.category ?? "Fruits"),
        qty,
        unit_bfv: physVal,
        demand: Number(cat.demand ?? 5),
        trend: String(cat.trend ?? "Stable"),
      });
    }

    sanitizedItems.sort((a, b) => Number(b.unit_bfv) - Number(a.unit_bfv));
    unitValues.sort((a, b) => b - a);
    const top4Bfv = unitValues.slice(0, 4).reduce((s, v) => s + v, 0);

    const { data: syncRes, error: syncErr } = await admin.rpc("bfv_srv_sync_bag", {
      p_token_hash: tokenHash,
      p_items_json: sanitizedItems,
      p_total_bfv: totalBfv,
      p_top4_bfv: top4Bfv,
      p_verified_trades: 0,
      p_machine_sig: machineSig,
      p_device_label: deviceLabel || "BFV Windows App",
    });

    if (syncErr) {
      return jsonResp(req, { ok: false, error: syncErr.message }, 500);
    }
    const resObj = (syncRes ?? {}) as Record<string, unknown>;
    if (resObj.banned) {
      return jsonResp(req, { ok: false, banned: true, reason: resObj.ban_reason, device_code: resObj.device_code }, 403);
    }
    if (!resObj.ok) {
      return jsonResp(req, { ok: false, error: String(resObj.error ?? "Sync failed") }, 401);
    }
    return jsonResp(req, {
      ok: true,
      synced_types: sanitizedItems.length,
      total_bfv: totalBfv,
      top4_bfv: top4Bfv,
      device_code: String(resObj.device_code ?? ""),
      email_normalized: String(resObj.email_normalized ?? ""),
      wallet_egp: Number(resObj.wallet_egp ?? 0),
      wallet_usdt: Number(resObj.wallet_usdt ?? 0),
      devices: resObj.devices ?? [],
      latest_release: relRows?.[0] ?? null,
    });
  }

  async function resolveHubTradeSlots(
    rawEntries: unknown,
    defaultMode: "physical" | "perm" = "physical"
  ): Promise<{
    slots: Array<Record<string, unknown>>;
    totalBfv: number;
    totalBeli: number;
    hasPerm: boolean;
    hasPhys: boolean;
  }> {
    const arr = Array.isArray(rawEntries) ? rawEntries.slice(0, 4) : [];
    const { data: catRows, error: catErr } = await admin
      .from("catalog_items")
      .select("slug, name, category, physical_value, perm_value, beli_price, demand, trend");
    if (catErr) throw new Error(catErr.message);

    const catMap = new Map<string, Record<string, unknown>>();
    for (const r of catRows ?? []) {
      catMap.set(String(r.slug).toLowerCase(), r as Record<string, unknown>);
    }

    const slots: Array<Record<string, unknown>> = [];
    let totalBfv = 0;
    let totalBeli = 0;
    let hasPerm = false;
    let hasPhys = false;

    for (const entry of arr) {
      if (!entry || typeof entry !== "object") continue;
      const obj = entry as Record<string, unknown>;
      const slug = String(obj.slug ?? "").trim().toLowerCase();
      const qty = Math.max(1, Math.min(10, Math.floor(Number(obj.qty ?? 1) || 1)));
      const cat = catMap.get(slug);
      if (!cat) continue;
      const itemMode = String(obj.mode ?? defaultMode).toLowerCase() === "perm" ? "perm" : "physical";
      const unitBfv = itemMode === "perm" ? Number(cat.perm_value ?? 0) || 0 : Number(cat.physical_value ?? 0) || 0;
      const unitBeli = itemMode === "perm" ? 0 : Number(cat.beli_price ?? 0) || 0;
      if (itemMode === "perm") hasPerm = true;
      else hasPhys = true;
      totalBfv += unitBfv * qty;
      totalBeli += unitBeli * qty;
      slots.push({
        slug,
        name: String(cat.name ?? slug),
        category: String(cat.category ?? "Fruits"),
        qty,
        unit_bfv: unitBfv,
        demand: Number(cat.demand ?? 5),
        trend: String(cat.trend ?? "Stable"),
        mode: itemMode,
      });
    }
    return { slots, totalBfv, totalBeli, hasPerm, hasPhys };
  }

  if (action === "list_hub_trades") {
    if (!checkRateLimit(`hub_list:${clientIp}`, 60, 60_000)) {
      return jsonResp(req, { ok: false, error: "Rate limit exceeded" }, 429);
    }
    const lim = Math.max(1, Math.min(50, Math.floor(Number(payload.limit ?? 30) || 30)));
    const { data: rows, error: listErr } = await admin
      .from("market_listings")
      .select(
        "id, seller_id, listing_type, mode, offering_json, wanting_json, offering_bfv, wanting_bfv, beli_ok, notes, open_to_offers, bag_verified, offers_count, created_at"
      )
      .eq("status", "active")
      .order("created_at", { ascending: false })
      .limit(lim);
    if (listErr) return jsonResp(req, { ok: false, error: listErr.message }, 500);

    const sellerIds = Array.from(new Set((rows ?? []).map((r) => String(r.seller_id)).filter(Boolean)));
    const profMap = new Map<string, Record<string, unknown>>();
    if (sellerIds.length > 0) {
      const { data: profRows } = await admin
        .from("profiles")
        .select("id, display_name, roblox_username, seller_tier")
        .in("id", sellerIds);
      for (const p of profRows ?? []) {
        profMap.set(String(p.id), p as Record<string, unknown>);
      }
    }
    const enriched = (rows ?? []).map((r) => ({
      ...r,
      seller: profMap.get(String(r.seller_id)) ?? null,
    }));
    return jsonResp(req, { ok: true, listings: enriched });
  }

  if (action === "publish_hub_listing") {
    const syncToken = (req.headers.get("x-bfv-sync-token") ?? "").trim();
    if (!syncToken.startsWith("bfv_sync_")) {
      return jsonResp(req, { ok: false, error: "Missing or invalid x-bfv-sync-token" }, 401);
    }
    const tokenHash = await sha256Hex(syncToken);
    if (!checkRateLimit(`pub:${tokenHash.slice(0, 16)}`, 10, 60_000)) {
      return jsonResp(req, { ok: false, error: "Too many publish requests. Wait a moment." }, 429);
    }

    const rawMode = String(payload.mode ?? "physical").toLowerCase() === "perm" ? "perm" : "physical";
    const [offRes, wantRes] = await Promise.all([
      resolveHubTradeSlots(payload.offering, rawMode),
      resolveHubTradeSlots(payload.wanting, rawMode),
    ]);
    if (offRes.slots.length === 0) {
      return jsonResp(req, { ok: false, error: "Select at least one valid catalog item to offer." }, 400);
    }
    const beliOk =
      wantRes.slots.length === 0 ||
      offRes.totalBeli <= 0 ||
      wantRes.totalBeli <= 0 ||
      Math.abs(offRes.totalBeli - wantRes.totalBeli) <= Math.max(offRes.totalBeli, wantRes.totalBeli) * 0.400001;
    const modeResolved =
      (offRes.hasPerm || wantRes.hasPerm) && (offRes.hasPhys || wantRes.hasPhys)
        ? "mixed"
        : offRes.hasPerm || wantRes.hasPerm
        ? "perm"
        : "physical";

    const { data, error } = await admin.rpc("bfv_srv_publish_listing", {
      p_token_hash: tokenHash,
      p_listing_type: String(payload.listing_type ?? "trade").trim().toLowerCase(),
      p_mode: modeResolved,
      p_offering_json: offRes.slots,
      p_wanting_json: wantRes.slots,
      p_offering_bfv: Math.round(offRes.totalBfv),
      p_wanting_bfv: Math.round(wantRes.totalBfv),
      p_beli_ok: beliOk,
      p_notes: String(payload.notes ?? "").trim().slice(0, 240),
      p_open_to_offers: Boolean(payload.open_to_offers ?? (wantRes.slots.length === 0)),
      p_machine_sig: String(payload.desktop_machine_sig ?? "").trim(),
      p_device_label: String(payload.device_label ?? "BFV Windows App").trim().slice(0, 60),
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 400);
    const out = (data ?? {}) as Record<string, unknown>;
    if (out.banned) {
      return jsonResp(req, { ok: false, banned: true, reason: out.ban_reason }, 403);
    }
    if (!out.ok) {
      return jsonResp(req, { ok: false, error: String(out.error ?? "Publish failed") }, 400);
    }
    return jsonResp(req, out);
  }

  if (action === "submit_hub_offer") {
    const syncToken = (req.headers.get("x-bfv-sync-token") ?? "").trim();
    if (!syncToken.startsWith("bfv_sync_")) {
      return jsonResp(req, { ok: false, error: "Missing or invalid x-bfv-sync-token" }, 401);
    }
    const tokenHash = await sha256Hex(syncToken);
    if (!checkRateLimit(`offer:${tokenHash.slice(0, 16)}`, 15, 60_000)) {
      return jsonResp(req, { ok: false, error: "Too many offer requests. Wait a moment." }, 429);
    }

    const listingId = Math.floor(Number(payload.listing_id ?? 0) || 0);
    if (listingId <= 0) {
      return jsonResp(req, { ok: false, error: "Invalid listing_id" }, 400);
    }
    const rawMode = String(payload.mode ?? "physical").toLowerCase() === "perm" ? "perm" : "physical";
    const offRes = await resolveHubTradeSlots(payload.offered, rawMode);
    if (offRes.slots.length === 0) {
      return jsonResp(req, { ok: false, error: "Offer must include at least one valid catalog item." }, 400);
    }

    const { data, error } = await admin.rpc("bfv_srv_submit_offer", {
      p_token_hash: tokenHash,
      p_listing_id: listingId,
      p_offered_json: offRes.slots,
      p_offered_bfv: Math.round(offRes.totalBfv),
      p_note: String(payload.note ?? "").trim().slice(0, 240),
      p_machine_sig: String(payload.desktop_machine_sig ?? "").trim(),
      p_device_label: String(payload.device_label ?? "BFV Windows App").trim().slice(0, 60),
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 400);
    const out = (data ?? {}) as Record<string, unknown>;
    if (out.banned) {
      return jsonResp(req, { ok: false, banned: true, reason: out.ban_reason }, 403);
    }
    if (!out.ok) {
      return jsonResp(req, { ok: false, error: String(out.error ?? "Submit offer failed") }, 400);
    }
    return jsonResp(req, out);
  }

  const authHdr = req.headers.get("authorization") ?? "";
  const jwt = authHdr.startsWith("Bearer ") ? authHdr.slice(7).trim() : "";
  if (!jwt) {
    return jsonResp(req, { ok: false, error: "Authorization Bearer token required" }, 401);
  }
  const { data: userData, error: userErr } = await admin.auth.getUser(jwt);
  if (userErr || !userData?.user) {
    return jsonResp(req, { ok: false, error: "Invalid or expired session" }, 401);
  }
  const user = userData.user;
  if (!checkRateLimit(`user:${user.id}:${clientIp}`, 90, 60_000)) {
    return jsonResp(req, { ok: false, error: "Rate limit exceeded. Please slow down." }, 429);
  }

  const isAdmin = String(user.app_metadata?.role ?? "") === "admin";
  const webFp = String(payload.web_fp ?? "").trim();

  async function verifyAdminAndDevice(): Promise<string | null> {
    if (!isAdmin) return "Admin privileges required";
    const { data: devOk, error: devErr } = await admin.rpc("bfv_srv_is_admin_device", {
      p_user_id: user.id,
      p_device_sig: webFp,
    });
    if (devErr) return devErr.message;
    if (!devOk) return "Admin Device Fingerprint verification failed (untrusted device)";
    return null;
  }

  if (action === "check_session") {
    const sigType = String(payload.signal_type ?? "web_fp") === "desktop_hmac" ? "desktop_hmac" : "web_fp";
    const devLabel = String(payload.device_label ?? "Browser / Device").trim().slice(0, 60);
    const platKind = String(payload.platform_kind ?? "pc").trim();
    const gSub = String(user.user_metadata?.sub ?? user.id);

    const { data, error } = await admin.rpc("bfv_srv_check_session", {
      p_user_id: user.id,
      p_raw_email: user.email ?? "",
      p_google_sub: gSub,
      p_device_sig: webFp,
      p_signal_type: sigType,
      p_device_label: devLabel || "Browser / Device",
      p_platform_kind: platKind,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    const resObj = (data ?? {}) as Record<string, unknown>;

    let isAdminDevice = false;
    if (isAdmin && webFp) {
      const { data: devOk } = await admin.rpc("bfv_srv_is_admin_device", {
        p_user_id: user.id,
        p_device_sig: webFp,
      });
      isAdminDevice = Boolean(devOk);
    }

    return jsonResp(req, {
      ok: true,
      allowed: Boolean(resObj.allowed),
      banned: Boolean(resObj.banned),
      ban_reason: String(resObj.ban_reason ?? ""),
      is_admin: isAdmin,
      is_admin_device: isAdminDevice,
      device_code: String(resObj.device_code ?? ""),
      email_normalized: String(resObj.email_normalized ?? ""),
      devices: resObj.devices ?? [],
      profile: resObj.profile ?? null,
    });
  }

  if (action === "manage_device") {
    const devId = Number(payload.device_id ?? 0);
    const op = String(payload.op ?? "").trim();
    const label = String(payload.label ?? "").trim();
    if (!devId || !["rename", "remove"].includes(op)) {
      return jsonResp(req, { ok: false, error: "Invalid device management request" }, 400);
    }
    const { data, error } = await admin.rpc("bfv_srv_manage_device", {
      p_user_id: user.id,
      p_device_id: devId,
      p_op: op,
      p_label: label,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "generate_sync_token") {
    if (!checkRateLimit(`token:${user.id}`, 8, 300_000)) {
      return jsonResp(req, { ok: false, error: "Too many token requests. Wait 5 minutes." }, 429);
    }
    const rawTok = genRandomToken("bfv_sync_", 20);
    const tokHash = await sha256Hex(rawTok);
    const { data: okSet, error } = await admin.rpc("bfv_srv_set_sync_token", {
      p_user_id: user.id,
      p_token_hash: tokHash,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    if (!okSet) return jsonResp(req, { ok: false, error: "Account suspended or unavailable" }, 403);
    return jsonResp(req, { ok: true, sync_token: rawTok });
  }

  if (action === "start_roblox_verify") {
    if (!checkRateLimit(`rbx_start:${user.id}`, 10, 300_000)) {
      return jsonResp(req, { ok: false, error: "Too many Roblox verification attempts. Wait a few minutes." }, 429);
    }
    const username = String(payload.roblox_username ?? "").trim();
    if (!username || username.length > 40) {
      return jsonResp(req, { ok: false, error: "Enter a valid Roblox username" }, 400);
    }
    const rbxResp = await fetch("https://users.roblox.com/v1/usernames/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ usernames: [username], excludeBannedUsers: false }),
    });
    if (!rbxResp.ok) {
      return jsonResp(req, { ok: false, error: "Roblox API lookup failed" }, 502);
    }
    const rbxJson = (await rbxResp.json()) as { data?: Array<{ id: number; name: string }> };
    const hit = rbxJson.data?.[0];
    if (!hit?.id) {
      return jsonResp(req, { ok: false, error: "Roblox username not found" }, 404);
    }
    const verifyCode = genRandomToken("BFV-VERIFY-", 4).toUpperCase();
    const { data, error } = await admin.rpc("bfv_srv_set_roblox_code", {
      p_user_id: user.id,
      p_roblox_uid: String(hit.id),
      p_code: verifyCode,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    const r = (data ?? {}) as Record<string, unknown>;
    if (r.banned) {
      return jsonResp(req, { ok: false, error: `This Roblox ID is permanently banned: ${r.reason}` }, 403);
    }
    return jsonResp(req, {
      ok: true,
      roblox_user_id: String(hit.id),
      roblox_username: String(hit.name),
      verify_code: verifyCode,
    });
  }

  if (action === "confirm_roblox_verify") {
    if (!checkRateLimit(`rbx_confirm:${user.id}`, 12, 300_000)) {
      return jsonResp(req, { ok: false, error: "Too many verification confirmations. Wait a few minutes." }, 429);
    }
    const uidStr = String(payload.roblox_user_id ?? "").trim();
    const uName = String(payload.roblox_username ?? "").trim();
    if (!/^\d+$/.test(uidStr)) {
      return jsonResp(req, { ok: false, error: "Invalid roblox_user_id" }, 400);
    }
    const uResp = await fetch(`https://users.roblox.com/v1/users/${uidStr}`);
    if (!uResp.ok) {
      return jsonResp(req, { ok: false, error: "Could not read Roblox profile" }, 502);
    }
    const uJson = (await uResp.json()) as { description?: string; name?: string };
    const { data, error } = await admin.rpc("bfv_srv_confirm_roblox", {
      p_user_id: user.id,
      p_roblox_uid: uidStr,
      p_roblox_username: String(uJson.name || uName),
      p_bio_text: String(uJson.description ?? ""),
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    const out = (data ?? {}) as Record<string, unknown>;
    if (!out.ok) {
      return jsonResp(req, { ok: false, error: String(out.error ?? "Code not found in Roblox bio") }, 400);
    }
    return jsonResp(req, out);
  }

  if (action === "admin_list_members") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const { data, error } = await admin.rpc("bfv_srv_admin_list_members");
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, { ok: true, members: data ?? [] });
  }

  if (action === "admin_set_rates") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const anchorEgp = Number(payload.anchor_price_egp ?? 95) || 95;
    const usdtEgp = Number(payload.usdt_to_egp ?? 55) || 55;
    const { data, error } = await admin.rpc("bfv_srv_admin_set_rates", {
      p_anchor_egp: anchorEgp,
      p_usdt_egp: usdtEgp,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_set_role") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const targetUserId = String(payload.target_user_id ?? "").trim();
    const role = String(payload.role ?? "member").trim();
    if (!targetUserId) return jsonResp(req, { ok: false, error: "target_user_id required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_set_role", {
      p_target_user_id: targetUserId,
      p_role: role,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_update_catalog") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const bulkItems = Array.isArray(payload.items) ? payload.items : null;
    if (bulkItems && bulkItems.length > 0) {
      const updatedSlugs: string[] = [];
      for (const rawEntry of bulkItems.slice(0, 120)) {
        if (!rawEntry || typeof rawEntry !== "object") continue;
        const entry = rawEntry as Record<string, unknown>;
        const slug = String(entry.slug ?? "").trim().toLowerCase();
        if (!slug) continue;
        const { error } = await admin.rpc("bfv_srv_admin_update_catalog", {
          p_slug: slug,
          p_physical_value: Number(entry.physical_value ?? 0) || 0,
          p_perm_value: Number(entry.perm_value ?? 0) || 0,
          p_demand: Number(entry.demand ?? 5) || 5,
          p_trend: String(entry.trend ?? "Stable").trim(),
          p_icon_url: entry.icon_url !== undefined ? String(entry.icon_url ?? "") : null,
        });
        if (error) return jsonResp(req, { ok: false, error: `${slug}: ${error.message}` }, 500);
        updatedSlugs.push(slug);
      }
      return jsonResp(req, { ok: true, updated_count: updatedSlugs.length, slugs: updatedSlugs });
    }
    const slug = String(payload.slug ?? "").trim().toLowerCase();
    const phys = Number(payload.physical_value ?? 0) || 0;
    const perm = Number(payload.perm_value ?? 0) || 0;
    const dem = Number(payload.demand ?? 5) || 5;
    const trend = String(payload.trend ?? "Stable").trim();
    const iconUrl = payload.icon_url !== undefined ? String(payload.icon_url ?? "") : null;
    if (!slug) return jsonResp(req, { ok: false, error: "slug required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_update_catalog", {
      p_slug: slug,
      p_physical_value: phys,
      p_perm_value: perm,
      p_demand: dem,
      p_trend: trend,
      p_icon_url: iconUrl,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_set_rank") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const targetUserId = String(payload.target_user_id ?? "").trim();
    if (!targetUserId) return jsonResp(req, { ok: false, error: "target_user_id required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_set_rank", {
      p_target_user_id: targetUserId,
      p_rank_badge: String(payload.rank_badge ?? "").trim().toLowerCase(),
      p_name_color: String(payload.name_color ?? "").trim(),
      p_name_glow: Boolean(payload.name_glow ?? true),
      p_rank_title: String(payload.rank_title ?? "").trim().slice(0, 40),
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_update_cash_prices") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const parseOptPrice = (v: unknown): number | null => {
      if (v === null || v === undefined || v === "") return null;
      const n = Number(v);
      if (!Number.isFinite(n) || n <= 0) return null;
      return Math.round(n * 100) / 100;
    };
    const rawItems = Array.isArray(payload.items) ? payload.items : [payload];
    const updatedSlugs: string[] = [];
    for (const rawEntry of rawItems.slice(0, 120)) {
      if (!rawEntry || typeof rawEntry !== "object") continue;
      const entry = rawEntry as Record<string, unknown>;
      const slug = String(entry.slug ?? "").trim().toLowerCase();
      if (!slug) continue;
      const { data, error } = await admin.rpc("bfv_srv_admin_update_cash_prices", {
        p_slug: slug,
        p_custom_egp: parseOptPrice(entry.custom_egp),
        p_custom_usdt: parseOptPrice(entry.custom_usdt),
        p_custom_perm_egp: parseOptPrice(entry.custom_perm_egp),
        p_custom_perm_usdt: parseOptPrice(entry.custom_perm_usdt),
      });
      if (error) return jsonResp(req, { ok: false, error: `${slug}: ${error.message}` }, 500);
      const out = (data ?? {}) as Record<string, unknown>;
      if (out.ok === false) return jsonResp(req, { ok: false, error: `${slug}: ${String(out.error ?? "Update failed")}` }, 400);
      updatedSlugs.push(slug);
    }
    if (updatedSlugs.length === 0) return jsonResp(req, { ok: false, error: "No valid catalog items provided" }, 400);
    return jsonResp(req, { ok: true, updated_count: updatedSlugs.length, slugs: updatedSlugs });
  }

  if (action === "submit_cash_price_request") {
    if (!checkRateLimit(`price_req:${user.id}`, 30, 60_000)) {
      return jsonResp(req, { ok: false, error: "Too many price requests. Please wait a moment." }, 429);
    }
    const parseOptPrice = (v: unknown): number | null => {
      if (v === null || v === undefined || v === "") return null;
      const n = Number(v);
      if (!Number.isFinite(n) || n <= 0) return null;
      return Math.round(n * 100) / 100;
    };
    const rawItems = Array.isArray(payload.items) ? payload.items : [payload];
    const reqIds: number[] = [];
    for (const rawEntry of rawItems.slice(0, 40)) {
      if (!rawEntry || typeof rawEntry !== "object") continue;
      const entry = rawEntry as Record<string, unknown>;
      const slug = String(entry.slug ?? "").trim().toLowerCase();
      if (!slug) continue;
      const { data, error } = await admin.rpc("bfv_srv_submit_cash_price_request", {
        p_requester_id: user.id,
        p_slug: slug,
        p_new_egp: parseOptPrice(entry.custom_egp),
        p_new_usdt: parseOptPrice(entry.custom_usdt),
        p_new_perm_egp: parseOptPrice(entry.custom_perm_egp),
        p_new_perm_usdt: parseOptPrice(entry.custom_perm_usdt),
        p_reason: String(entry.reason ?? payload.reason ?? "").trim().slice(0, 200),
      });
      if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
      const out = (data ?? {}) as Record<string, unknown>;
      if (!out.ok) {
        return jsonResp(req, { ok: false, error: String(out.error ?? "Failed to submit cash price request") }, 403);
      }
      if (out.request_id) reqIds.push(Number(out.request_id));
    }
    if (reqIds.length === 0) {
      return jsonResp(req, { ok: false, error: "No valid catalog items provided" }, 400);
    }
    return jsonResp(req, { ok: true, count: reqIds.length, request_ids: reqIds });
  }

  if (action === "submit_price_change_request") {
    if (!checkRateLimit(`price_req:${user.id}`, 30, 60_000)) {
      return jsonResp(req, { ok: false, error: "Too many price requests. Please wait a moment." }, 429);
    }
    const rawItems = Array.isArray(payload.items)
      ? payload.items
      : [
          {
            slug: payload.slug,
            physical_value: payload.physical_value,
            perm_value: payload.perm_value,
            demand: payload.demand,
            trend: payload.trend,
            icon_url: payload.icon_url,
            reason: payload.reason,
          },
        ];
    const reqIds: number[] = [];
    for (const rawEntry of rawItems.slice(0, 40)) {
      if (!rawEntry || typeof rawEntry !== "object") continue;
      const entry = rawEntry as Record<string, unknown>;
      const slug = String(entry.slug ?? "").trim().toLowerCase();
      if (!slug) continue;
      const { data, error } = await admin.rpc("bfv_srv_submit_price_request", {
        p_requester_id: user.id,
        p_slug: slug,
        p_new_physical: Number(entry.physical_value ?? 0) || 0,
        p_new_perm: Number(entry.perm_value ?? 0) || 0,
        p_new_demand: Number(entry.demand ?? 5) || 5,
        p_new_trend: String(entry.trend ?? "Stable").trim(),
        p_new_icon_url: entry.icon_url !== undefined ? String(entry.icon_url ?? "") : null,
        p_reason: String(entry.reason ?? payload.reason ?? "").trim().slice(0, 200),
      });
      if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
      const out = (data ?? {}) as Record<string, unknown>;
      if (!out.ok) {
        return jsonResp(req, { ok: false, error: String(out.error ?? "Failed to submit price request") }, 403);
      }
      if (out.request_id) reqIds.push(Number(out.request_id));
    }
    if (reqIds.length === 0) {
      return jsonResp(req, { ok: false, error: "No valid catalog items provided" }, 400);
    }
    return jsonResp(req, { ok: true, count: reqIds.length, request_ids: reqIds });
  }

  if (action === "admin_list_price_requests") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const statusFilter = String(payload.status ?? "all").trim().toLowerCase();
    let reqQuery = admin
      .from("price_change_requests")
      .select("*")
      .order("created_at", { ascending: false })
      .limit(100);
    if (["pending", "approved", "rejected"].includes(statusFilter)) {
      reqQuery = reqQuery.eq("status", statusFilter);
    }
    const { data: reqRows, error: reqErr } = await reqQuery;
    if (reqErr) return jsonResp(req, { ok: false, error: reqErr.message }, 500);
    const rows = (reqRows ?? []) as Array<Record<string, unknown>>;
    const requesterIds = Array.from(new Set(rows.map((r) => String(r.requester_id ?? "")).filter(Boolean)));
    const profMap = new Map<string, Record<string, unknown>>();
    if (requesterIds.length > 0) {
      const { data: profs } = await admin
        .from("profiles")
        .select("id,display_name,site_role,rank_badge,name_color,name_glow,rank_title,roblox_username")
        .in("id", requesterIds);
      for (const p of (profs ?? []) as Array<Record<string, unknown>>) {
        profMap.set(String(p.id), p);
      }
    }
    const enriched = rows.map((r) => {
      const p = profMap.get(String(r.requester_id ?? ""));
      return {
        ...r,
        requester_name: String(p?.display_name ?? r.requester_name ?? "Mod"),
        requester_role: String(p?.site_role ?? r.requester_role ?? "member"),
        requester_rank_badge: String(p?.rank_badge ?? ""),
        requester_name_color: String(p?.name_color ?? ""),
        requester_name_glow: p?.name_glow !== false,
        requester_rank_title: String(p?.rank_title ?? ""),
        requester_roblox: String(p?.roblox_username ?? ""),
      };
    });
    return jsonResp(req, { ok: true, requests: enriched });
  }

  if (action === "admin_review_price_request") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const reqId = Math.floor(Number(payload.request_id ?? 0) || 0);
    const decision = String(payload.decision ?? "").trim().toLowerCase();
    if (reqId <= 0 || !["approved", "rejected"].includes(decision)) {
      return jsonResp(req, { ok: false, error: "Valid request_id and decision required" }, 400);
    }
    const { data: reqMeta } = await admin
      .from("price_change_requests")
      .select("request_kind")
      .eq("id", reqId)
      .maybeSingle();
    const rpcName =
      (reqMeta as { request_kind?: string } | null)?.request_kind === "cash_price"
        ? "bfv_srv_review_cash_price_request"
        : "bfv_srv_review_price_request";
    const { data, error } = await admin.rpc(rpcName, {
      p_admin_id: user.id,
      p_request_id: reqId,
      p_decision: decision,
      p_review_note: String(payload.review_note ?? "").trim().slice(0, 200),
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    const out = (data ?? {}) as Record<string, unknown>;
    if (!out.ok) return jsonResp(req, { ok: false, error: String(out.error ?? "Review failed") }, 400);
    return jsonResp(req, out);
  }

  if (action === "admin_ban") {
    let allowedBan = false;
    const deny = await verifyAdminAndDevice();
    if (!deny) {
      allowedBan = true;
    } else {
      const { data: prof } = await admin.from("profiles").select("site_role, is_banned").eq("id", user.id).maybeSingle();
      if (prof && prof.site_role === "mod" && !prof.is_banned) allowedBan = true;
    }
    if (!allowedBan) return jsonResp(req, { ok: false, error: deny || "Moderator or Admin privileges required" }, 403);

    const accusedId = String(payload.accused_id ?? "").trim();
    const reason = String(payload.reason ?? "Confirmed scam / fraud").trim();
    const reportId = payload.report_id ? Number(payload.report_id) : null;
    if (!accusedId) return jsonResp(req, { ok: false, error: "accused_id required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_ban_propagate", {
      p_admin_id: user.id,
      p_accused_id: accusedId,
      p_reason: reason,
      p_report_id: reportId,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_adjust_wallet") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const targetUserId = String(payload.target_user_id ?? "").trim();
    const deltaEgp = Number(payload.delta_egp ?? 0) || 0;
    const deltaUsdt = Number(payload.delta_usdt ?? 0) || 0;
    const note = String(payload.note ?? "").trim();
    if (!targetUserId) return jsonResp(req, { ok: false, error: "target_user_id required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_adjust_wallet", {
      p_admin_id: user.id,
      p_target_user_id: targetUserId,
      p_delta_egp: deltaEgp,
      p_delta_usdt: deltaUsdt,
      p_note: note,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_broadcast") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const title = String(payload.title ?? "").trim().slice(0, 120);
    const body = String(payload.body ?? "").trim().slice(0, 1000);
    const targetUid = String(payload.target_uid ?? "").trim() || null;
    if (!body) return jsonResp(req, { ok: false, error: "Notification message cannot be empty" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_broadcast", {
      p_admin_id: user.id,
      p_title: title,
      p_body: body,
      p_target_uid: targetUid,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_set_display_name") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const targetUid = String(payload.target_uid ?? "").trim();
    const newName = String(payload.new_name ?? "").trim().slice(0, 40);
    if (!targetUid) return jsonResp(req, { ok: false, error: "target_uid required" }, 400);
    const { data, error } = await admin.rpc("bfv_srv_admin_set_display_name", {
      p_admin_id: user.id,
      p_target_uid: targetUid,
      p_new_name: newName,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  if (action === "admin_update_chat_settings") {
    const deny = await verifyAdminAndDevice();
    if (deny) return jsonResp(req, { ok: false, error: deny }, 403);
    const autoLinks = Boolean(payload.auto_links ?? true);
    const allowRoblox = Boolean(payload.allow_roblox ?? false);
    const autoProfanity = Boolean(payload.auto_profanity ?? true);
    const rawWords = Array.isArray(payload.blocked_words) ? payload.blocked_words : [];
    const blockedWords = rawWords
      .map((w) => String(w ?? "").trim())
      .filter((w) => w.length >= 2)
      .slice(0, 200);
    const { data, error } = await admin.rpc("bfv_srv_admin_update_chat_settings", {
      p_auto_links: autoLinks,
      p_allow_roblox: allowRoblox,
      p_auto_profanity: autoProfanity,
      p_blocked_words: blockedWords,
    });
    if (error) return jsonResp(req, { ok: false, error: error.message }, 500);
    return jsonResp(req, data ?? { ok: true });
  }

  return jsonResp(req, { ok: false, error: `Unknown action: ${action}` }, 400);
});
