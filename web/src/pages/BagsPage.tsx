import { FormEvent } from "react";
import { Session } from "@supabase/supabase-js";
import { FruitIcon, StyledUserName } from "../components/FruitIcon";
import { TabId } from "../hooks/useHashRoute";
import {
  computeBagCashTotals,
  computeCashValuation,
  formatValue,
  resolveItemCashValuation,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { BagSnapshotRow, CatalogItem, DeviceEntry, Lang, ProfileRow } from "../lib/types";

interface BagsPageProps {
  lang: Lang;
  session: Session | null;
  banState: { banned: boolean; reason: string };
  myProfile: ProfileRow | null;
  myBag: BagSnapshotRow | null | undefined;
  catalog: CatalogItem[];
  catalogMap: Map<string, CatalogItem>;
  profiles: Record<string, ProfileRow>;
  bags: BagSnapshotRow[];
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  syncTokenOut: string;
  manualBagSlug: string;
  manualBagQty: number;
  rbxUsernameInput: string;
  rbxVerifyState: { uid: string; name: string; code: string } | null;
  emailNormalized: string;
  deviceCode: string;
  myDevices: DeviceEntry[];
  onGenerateSyncToken: () => void;
  onAddManualBagItem: (e: FormEvent) => void;
  onRemoveManualBagItem: (slug: string) => void;
  onManualBagSlugChange: (val: string) => void;
  onManualBagQtyChange: (val: number) => void;
  onRbxUsernameChange: (val: string) => void;
  onStartRobloxVerify: () => void;
  onConfirmRobloxVerify: () => void;
  onRenameDevice: (dev: DeviceEntry) => void;
  onRemoveDevice: (dev: DeviceEntry) => void;
  onNavigate: (tab: TabId | string, params?: Record<string, string>) => void;
}

export function BagsPage({
  lang,
  session,
  banState,
  myProfile,
  myBag,
  catalog,
  catalogMap,
  profiles,
  bags,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  syncTokenOut,
  manualBagSlug,
  manualBagQty,
  rbxUsernameInput,
  rbxVerifyState,
  emailNormalized,
  deviceCode,
  myDevices,
  onGenerateSyncToken,
  onAddManualBagItem,
  onRemoveManualBagItem,
  onManualBagSlugChange,
  onManualBagQtyChange,
  onRbxUsernameChange,
  onStartRobloxVerify,
  onConfirmRobloxVerify,
  onRenameDevice,
  onRemoveDevice,
  onNavigate,
}: BagsPageProps) {
  return (
    <>
      {session && !banState.banned ? (
        <div className="grid-cards" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))", marginBottom: 14 }}>
          <section className="card" style={{ marginBottom: 0 }}>
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "myBagTitle")}
            </h3>
            <p className="muted">{t(lang, "syncTokenHelp")}</p>
            <div className="controls-row" style={{ marginBottom: 10 }}>
              <button className="btn btn-primary" onClick={onGenerateSyncToken}>
                {t(lang, "genSyncTokenBtn")}
              </button>
              {syncTokenOut && (
                <input
                  id="bfv-bag-search"
                  name="bag_search"
                  className="input"
                  readOnly
                  value={syncTokenOut}
                  style={{ flex: 1 }}
                  onClick={(e) => (e.target as HTMLInputElement).select()}
                />
              )}
            </div>

            <form onSubmit={onAddManualBagItem} className="controls-row">
              <select
                id="bfv-manual-bag-slug"
                name="manual_bag_slug"
                value={manualBagSlug}
                onChange={(e) => onManualBagSlugChange(e.target.value)}
              >
                {catalog.map((c) => (
                  <option key={c.slug} value={c.slug}>
                    {c.name} ({formatValue(c.physical_value)})
                  </option>
                ))}
              </select>
              <input
                id="bfv-manual-bag-qty"
                name="manual_bag_qty"
                className="input"
                type="number"
                min={1}
                max={99}
                style={{ width: 70 }}
                value={manualBagQty}
                onChange={(e) => onManualBagQtyChange(Math.max(1, Number(e.target.value) || 1))}
              />
              <button className="btn btn-green" type="submit">
                Save to My Bag
              </button>
            </form>
            {myBag && (myBag.items_json ?? []).length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                  <strong className="green">
                    {t(lang, "myBagItemsTitle")} {(myBag.items_json ?? []).length} types •{" "}
                    {formatValue(myBag.total_bfv)} (
                    {computeBagCashTotals(myBag.items_json ?? [], catalogMap, kitsuneBfv, anchorEgp, usdtEgp, "physical").fairEgp.toFixed(1)} EGP)
                  </strong>
                  {myProfile?.roblox_username && (
                    <span className="badge badge-gold">@{myProfile.roblox_username}</span>
                  )}
                </div>
                <div className="controls-row">
                  {(myBag.items_json ?? []).map((it) => {
                    const catIt = catalogMap.get(it.slug);
                    const unitCv = catIt
                      ? resolveItemCashValuation(catIt, it.mode === "perm" ? "perm" : "physical", kitsuneBfv, anchorEgp, usdtEgp)
                      : computeCashValuation(it.unit_bfv ?? 0, kitsuneBfv, anchorEgp, usdtEgp);
                    const cv = { fairEgp: unitCv.fairEgp * it.qty };
                    return (
                      <div
                        key={it.slug}
                        className="badge badge-neutral"
                        style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "5px 8px" }}
                      >
                        <FruitIcon slug={it.slug} name={it.name} iconUrl={catalogMap.get(it.slug)?.icon_url} size={20} />
                        <span>
                          <strong>{it.name}</strong> ×{it.qty} ({cv.fairEgp.toFixed(1)} EGP)
                        </span>
                        <button
                          type="button"
                          className="btn btn-green"
                          style={{ padding: "2px 6px", fontSize: "0.72rem" }}
                          onClick={() => {
                            onNavigate("/trades", {
                              draft_g: `${it.slug}:p`,
                              draft_type: "cash_sell",
                            });
                          }}
                        >
                          {t(lang, "sellFromBagBtn")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger"
                          style={{ padding: "2px 6px", fontSize: "0.72rem" }}
                          title="Remove from bag"
                          onClick={() => onRemoveManualBagItem(it.slug)}
                        >
                          ✕
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </section>

          <section className="card" style={{ marginBottom: 0 }}>
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "verifyRobloxTitle")}
            </h3>
            {myProfile?.roblox_verified ? (
              <div className="green">
                ✅ Verified: {myProfile.roblox_username} (ID: {myProfile.roblox_user_id})
              </div>
            ) : (
              <div className="controls-row">
                <input
                  className="input"
                  placeholder="Roblox username..."
                  value={rbxUsernameInput}
                  onChange={(e) => onRbxUsernameChange(e.target.value)}
                />
                <button className="btn btn-primary" onClick={onStartRobloxVerify}>
                  {t(lang, "startVerifyBtn")}
                </button>
                {rbxVerifyState && (
                  <div style={{ marginTop: 8, width: "100%" }}>
                    <div className="gold">Put this code in your Roblox Bio: {rbxVerifyState.code}</div>
                    <button className="btn btn-green" style={{ marginTop: 6 }} onClick={onConfirmRobloxVerify}>
                      {t(lang, "confirmVerifyBtn")}
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>

          <section className="card" style={{ marginBottom: 0 }}>
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "devicesTitle")}
            </h3>
            <div className="muted" style={{ marginBottom: 8 }}>
              Gmail: <strong className="gold">{emailNormalized || session.user.email}</strong> • Current Device:{" "}
              <span className="badge badge-gold">{deviceCode || "DEV-..."}</span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {myDevices.map((d) => (
                <div key={d.id} className="controls-row" style={{ justifyContent: "space-between", background: "#0b1019", padding: "6px 8px", borderRadius: 6 }}>
                  <div>
                    <strong>{d.device_label}</strong> <span className="badge badge-neutral">{d.device_code}</span>{" "}
                    <span className="badge badge-hot">{d.signal_type === "desktop_hmac" ? "Desktop App" : d.platform_kind.toUpperCase()}</span>
                  </div>
                  <div className="controls-row">
                    <button className="btn" onClick={() => onRenameDevice(d)}>✏️</button>
                    <button className="btn btn-danger" onClick={() => onRemoveDevice(d)}>✕</button>
                  </div>
                </div>
              ))}
              {myDevices.length === 0 && <div className="muted">Syncing device fingerprint...</div>}
            </div>
          </section>
        </div>
      ) : (
        <div className="banner-info">{t(lang, "needLoginMsg")}</div>
      )}

      <section className="card">
        <h3 style={{ marginTop: 0 }} className="gold">
          {t(lang, "bagsTitle")}
        </h3>
        <div className="grid-cards">
          {bags.map((b) => {
            const prof = profiles[b.user_id];
            const cv = computeBagCashTotals(b.items_json ?? [], catalogMap, kitsuneBfv, anchorEgp, usdtEgp, "physical");
            return (
              <div key={b.user_id} className="card" style={{ marginBottom: 0, background: "var(--card-alt)" }}>
                <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                  <strong>
                    <StyledUserName name={prof?.display_name || "Trader"} profile={prof} lang={lang} showTitle />
                    {prof?.roblox_username && (
                      <span className="badge badge-gold" style={{ marginInlineStart: 6 }}>
                        @{prof.roblox_username}
                      </span>
                    )}
                  </strong>
                  <span className={`badge ${b.desktop_verified ? "badge-hot" : "badge-neutral"}`}>
                    {b.desktop_verified ? t(lang, "desktopSyncedBadge") : t(lang, "manualBadge")}
                  </span>
                </div>
                <div className="muted" style={{ marginBottom: 8 }}>
                  Total: <span className="gold">{formatValue(b.total_bfv)}</span> ({cv.fairEgp.toFixed(1)} EGP) • Top-4:{" "}
                  {formatValue(b.top4_bfv)}
                </div>
                <div className="controls-row">
                  {(b.items_json ?? []).map((it) => (
                    <span key={it.slug} className="badge badge-neutral" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                      <FruitIcon slug={it.slug} name={it.name} iconUrl={catalogMap.get(it.slug)?.icon_url} size={18} />
                      {it.name} ×{it.qty}
                    </span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
