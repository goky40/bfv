import { FormEvent, lazy, Suspense } from "react";
import { Session } from "@supabase/supabase-js";
import { FruitIcon, StyledUserName } from "../components/FruitIcon";
import { formatValue } from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { callHubApi, getBrowserSoftSignal } from "../lib/supabase";
import { AdminMemberRow, CatalogItem, Lang } from "../lib/types";

const FullCatalogPriceEditorPanel = lazy(() =>
  import("../components/AdminPriceAndRanksPanel").then((m) => ({ default: m.FullCatalogPriceEditorPanel }))
);
const MemberRankEditorControls = lazy(() =>
  import("../components/AdminPriceAndRanksPanel").then((m) => ({ default: m.MemberRankEditorControls }))
);

interface AdminPageProps {
  lang: Lang;
  session: Session;
  isAdmin: boolean;
  isAdminDevice: boolean;
  canProposePrices: boolean;
  deviceCode: string;
  catalog: CatalogItem[];
  anchorEgp: number;
  usdtEgp: number;
  kitsuneBfv: number;
  editCatSlug: string;
  editCatPhys: string;
  editCatPerm: string;
  editCatDemand: string;
  editCatTrend: string;
  editCatIconUrl: string;
  adminMembers: AdminMemberRow[];
  walletTargetUid: string;
  walletDeltaEgp: string;
  walletDeltaUsdt: string;
  walletNote: string;
  broadcastTargetUid: string;
  broadcastTitle: string;
  broadcastBody: string;
  autoDeleteLinks: boolean;
  allowRobloxLinks: boolean;
  autoDeleteProfanity: boolean;
  blockedWordsInput: string;
  onAnchorEgpChange: (v: number) => void;
  onUsdtEgpChange: (v: number) => void;
  onAdminSaveRates: (e: FormEvent) => void;
  onReloadPublicData: () => void;
  onStatusNotice: (msg: string) => void;
  onSelectEditCatalog: (slug: string) => void;
  onEditCatPhysChange: (v: string) => void;
  onEditCatPermChange: (v: string) => void;
  onEditCatDemandChange: (v: string) => void;
  onEditCatTrendChange: (v: string) => void;
  onEditCatIconUrlChange: (v: string) => void;
  onAdminSaveCatalog: (e: FormEvent) => void;
  onWalletTargetChange: (v: string) => void;
  onWalletDeltaEgpChange: (v: string) => void;
  onWalletDeltaUsdtChange: (v: string) => void;
  onWalletNoteChange: (v: string) => void;
  onAdminAdjustWallet: (e: FormEvent) => void;
  onBroadcastTargetChange: (v: string) => void;
  onBroadcastTitleChange: (v: string) => void;
  onBroadcastBodyChange: (v: string) => void;
  onAdminSendBroadcast: (e: FormEvent) => void;
  onAutoDeleteLinksChange: (v: boolean) => void;
  onAllowRobloxLinksChange: (v: boolean) => void;
  onAutoDeleteProfanityChange: (v: boolean) => void;
  onBlockedWordsChange: (v: string) => void;
  onAdminSaveChatFilter: (e: FormEvent) => void;
  onClearChatRoom: (room: string) => void;
  onLoadAdminMembers: () => void;
  onAdminRenameMember: (m: AdminMemberRow, resetToGoogle?: boolean) => void;
  onAdminBanMemberDirect: (id: string, name: string) => void;
  onAdminSetRole: (m: AdminMemberRow, nextRole: "member" | "price_mod" | "mod") => void;
  onAdminSaveRank: (
    m: AdminMemberRow,
    rankBadge: string,
    nameColor: string,
    nameGlow: boolean,
    rankTitle: string
  ) => void;
}

export function AdminPage({
  lang,
  session,
  isAdmin,
  isAdminDevice,
  canProposePrices,
  deviceCode,
  catalog,
  anchorEgp,
  usdtEgp,
  kitsuneBfv,
  editCatSlug,
  editCatPhys,
  editCatPerm,
  editCatDemand,
  editCatTrend,
  editCatIconUrl,
  adminMembers,
  walletTargetUid,
  walletDeltaEgp,
  walletDeltaUsdt,
  walletNote,
  broadcastTargetUid,
  broadcastTitle,
  broadcastBody,
  autoDeleteLinks,
  allowRobloxLinks,
  autoDeleteProfanity,
  blockedWordsInput,
  onAnchorEgpChange,
  onUsdtEgpChange,
  onAdminSaveRates,
  onReloadPublicData,
  onStatusNotice,
  onSelectEditCatalog,
  onEditCatPhysChange,
  onEditCatPermChange,
  onEditCatDemandChange,
  onEditCatTrendChange,
  onEditCatIconUrlChange,
  onAdminSaveCatalog,
  onWalletTargetChange,
  onWalletDeltaEgpChange,
  onWalletDeltaUsdtChange,
  onWalletNoteChange,
  onAdminAdjustWallet,
  onBroadcastTargetChange,
  onBroadcastTitleChange,
  onBroadcastBodyChange,
  onAdminSendBroadcast,
  onAutoDeleteLinksChange,
  onAllowRobloxLinksChange,
  onAutoDeleteProfanityChange,
  onBlockedWordsChange,
  onAdminSaveChatFilter,
  onClearChatRoom,
  onLoadAdminMembers,
  onAdminRenameMember,
  onAdminBanMemberDirect,
  onAdminSetRole,
  onAdminSaveRank,
}: AdminPageProps) {
  return (
    <>
      {isAdmin && isAdminDevice && (
        <section className="card">
          <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <h3 style={{ margin: 0 }} className="gold">
              {t(lang, "adminRatesTitle")}
            </h3>
            <span className="badge badge-hot">👑 Admin Device Verified: {deviceCode}</span>
          </div>
          <form onSubmit={onAdminSaveRates} className="controls-row">
            <label className="muted">
              {t(lang, "kitsuneLabel")}{" "}
              <input
                type="number"
                className="input"
                style={{ width: 95 }}
                value={anchorEgp}
                min={1}
                onChange={(e) => onAnchorEgpChange(Math.max(1, Number(e.target.value) || 95))}
              />
            </label>
            <label className="muted">
              {t(lang, "usdtLabel")}{" "}
              <input
                type="number"
                className="input"
                style={{ width: 95 }}
                value={usdtEgp}
                min={1}
                onChange={(e) => onUsdtEgpChange(Math.max(1, Number(e.target.value) || 55))}
              />
            </label>
            <button className="btn btn-green" type="submit">
              💾 Save Global Rates
            </button>
          </form>
        </section>
      )}

      <Suspense fallback={<div className="card muted" style={{ textAlign: "center", padding: 20 }}>Loading Price Editor...</div>}>
        <FullCatalogPriceEditorPanel
          lang={lang}
          catalog={catalog}
          anchorEgp={anchorEgp}
          usdtEgp={usdtEgp}
          kitsuneBfv={kitsuneBfv}
          isVerifiedAdmin={isAdmin && isAdminDevice}
          canProposePrices={canProposePrices}
          session={session}
          callHubApi={callHubApi}
          getBrowserSoftSignal={getBrowserSoftSignal}
          onReloadPublicData={onReloadPublicData}
          onStatusNotice={onStatusNotice}
        />
      </Suspense>

      {isAdmin && isAdminDevice && (
        <section className="card">
          <h3 style={{ marginTop: 0 }} className="gold">
            {t(lang, "adminCatalogTitle")} (Custom Icon / Quick Single)
          </h3>
          <form onSubmit={onAdminSaveCatalog} className="controls-row">
            <FruitIcon slug={editCatSlug} iconUrl={editCatIconUrl} size={28} />
            <select value={editCatSlug} onChange={(e) => onSelectEditCatalog(e.target.value)}>
              {catalog.map((c) => (
                <option key={c.slug} value={c.slug}>
                  {c.name} ({formatValue(c.physical_value)})
                </option>
              ))}
            </select>
            <label className="muted">
              Phys:{" "}
              <input
                type="number"
                className="input"
                style={{ width: 120 }}
                value={editCatPhys}
                onChange={(e) => onEditCatPhysChange(e.target.value)}
              />
            </label>
            <label className="muted">
              Perm:{" "}
              <input
                type="number"
                className="input"
                style={{ width: 120 }}
                value={editCatPerm}
                onChange={(e) => onEditCatPermChange(e.target.value)}
              />
            </label>
            <label className="muted">
              Demand:{" "}
              <input
                type="number"
                className="input"
                style={{ width: 70 }}
                min={0}
                max={10}
                value={editCatDemand}
                onChange={(e) => onEditCatDemandChange(e.target.value)}
              />
            </label>
            <select value={editCatTrend} onChange={(e) => onEditCatTrendChange(e.target.value)}>
              {["Overpaid", "Doing Well", "Recovering", "Fluctuating", "Stable", "Underpaid", "Declining", "Lowering"].map((tr) => (
                <option key={tr} value={tr}>
                  {tr}
                </option>
              ))}
            </select>
            <input
              className="input"
              style={{ flex: 1, minWidth: 200 }}
              placeholder="Custom Icon URL (empty = default ./icons/slug.png)"
              value={editCatIconUrl}
              onChange={(e) => onEditCatIconUrlChange(e.target.value)}
            />
            <button className="btn btn-green" type="submit">
              {t(lang, "adminSaveCatalog")}
            </button>
          </form>
        </section>
      )}

      {isAdmin && isAdminDevice && (
        <>
          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminWalletTitle")}
            </h3>
            <form onSubmit={onAdminAdjustWallet} className="controls-row">
              <select value={walletTargetUid} onChange={(e) => onWalletTargetChange(e.target.value)}>
                <option value="">Select Member...</option>
                {adminMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.email_normalized}) — {Number(m.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(m.wallet_usdt ?? 0).toFixed(2)}
                  </option>
                ))}
              </select>
              <input
                className="input"
                type="number"
                step="0.5"
                style={{ width: 110 }}
                placeholder="+/- EGP"
                value={walletDeltaEgp}
                onChange={(e) => onWalletDeltaEgpChange(e.target.value)}
              />
              <input
                className="input"
                type="number"
                step="0.5"
                style={{ width: 110 }}
                placeholder="+/- USDT"
                value={walletDeltaUsdt}
                onChange={(e) => onWalletDeltaUsdtChange(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 160 }}
                placeholder="Note..."
                value={walletNote}
                onChange={(e) => onWalletNoteChange(e.target.value)}
              />
              <button className="btn btn-green" type="submit">
                {t(lang, "applyWalletBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminBroadcastTitle")}
            </h3>
            <form onSubmit={onAdminSendBroadcast} className="controls-row">
              <select value={broadcastTargetUid} onChange={(e) => onBroadcastTargetChange(e.target.value)}>
                <option value="">{t(lang, "broadcastTargetAll")}</option>
                {adminMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.email_normalized})
                  </option>
                ))}
              </select>
              <input
                className="input"
                style={{ minWidth: 200 }}
                placeholder={t(lang, "broadcastTitlePh")}
                value={broadcastTitle}
                onChange={(e) => onBroadcastTitleChange(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 240 }}
                placeholder={t(lang, "broadcastBodyPh")}
                value={broadcastBody}
                onChange={(e) => onBroadcastBodyChange(e.target.value)}
              />
              <button className="btn btn-primary" type="submit">
                {t(lang, "sendBroadcastBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminChatModTitle")}
            </h3>
            <form onSubmit={onAdminSaveChatFilter} className="controls-row" style={{ marginBottom: 10 }}>
              <label>
                <input
                  type="checkbox"
                  checked={autoDeleteLinks}
                  onChange={(e) => onAutoDeleteLinksChange(e.target.checked)}
                />{" "}
                {t(lang, "autoLinksLabel")}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={allowRobloxLinks}
                  onChange={(e) => onAllowRobloxLinksChange(e.target.checked)}
                />{" "}
                {t(lang, "allowRobloxLabel")}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={autoDeleteProfanity}
                  onChange={(e) => onAutoDeleteProfanityChange(e.target.checked)}
                />{" "}
                {t(lang, "autoProfanityLabel")}
              </label>
              <div style={{ width: "100%" }}>
                <div className="muted" style={{ marginBottom: 4 }}>{t(lang, "blockedWordsLabel")}</div>
                <input
                  className="input"
                  style={{ width: "100%" }}
                  value={blockedWordsInput}
                  onChange={(e) => onBlockedWordsChange(e.target.value)}
                  placeholder="scam, cheat, hack, ..."
                />
              </div>
              <button className="btn btn-green" type="submit">
                {t(lang, "saveChatFilterBtn")}
              </button>
              <button type="button" className="btn btn-primary" onClick={() => onClearChatRoom("global")}>
                {t(lang, "clearGlobalChatBtn")}
              </button>
              <button type="button" className="btn btn-danger" onClick={() => onClearChatRoom("__ALL__")}>
                {t(lang, "clearAllChatsBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
              <h3 style={{ margin: 0 }} className="gold">
                {t(lang, "adminMembersTitle")}
              </h3>
              <button className="btn" onClick={onLoadAdminMembers}>
                🔄 Refresh Members
              </button>
            </div>
            <div className="grid-cards">
              {adminMembers.map((m) => (
                <div key={m.id} className="card" style={{ marginBottom: 0, background: "var(--card-alt)" }}>
                  <div className="controls-row" style={{ justifyContent: "space-between" }}>
                    <strong>
                      <StyledUserName name={m.display_name} profile={m} lang={lang} showTitle />
                    </strong>
                    <span className={`badge ${m.is_banned ? "badge-warn" : "badge-hot"}`}>
                      {m.is_banned ? "BANNED" : m.seller_tier}
                    </span>
                  </div>
                  <div className="muted" style={{ marginTop: 4 }}>
                    Gmail: <strong className="gold">{m.email_normalized || "—"}</strong>
                  </div>
                  <div className="muted">
                    Bag: <strong className="gold">{formatValue(m.bag_total_bfv)}</strong> ({m.bag_items_count} types) • Wallet:{" "}
                    <strong className="green">
                      {Number(m.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(m.wallet_usdt ?? 0).toFixed(2)}
                    </strong>
                  </div>
                  {m.roblox_username && (
                    <div className="muted">
                      Roblox: {m.roblox_username} (ID: {m.roblox_user_id})
                    </div>
                  )}
                  <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                    {(m.devices ?? []).map((d) => (
                      <div key={d.id} className="controls-row" style={{ justifyContent: "space-between", background: "#0b1019", padding: "4px 8px", borderRadius: 5, fontSize: "0.82rem" }}>
                        <span>
                          {d.device_label} <span className="badge badge-neutral">{d.device_code}</span>
                        </span>
                        <span className="muted">{d.signal_type}</span>
                      </div>
                    ))}
                  </div>
                  <div className="controls-row" style={{ marginTop: 10 }}>
                    <button className="btn btn-green" onClick={() => onWalletTargetChange(m.id)}>
                      💳 Select for Wallet
                    </button>
                    <button className="btn" onClick={() => onAdminRenameMember(m, false)}>
                      {t(lang, "adminRenameBtn")}
                    </button>
                    <button className="btn" onClick={() => onAdminRenameMember(m, true)}>
                      {t(lang, "adminResetNameBtn")}
                    </button>
                    {!m.is_banned && (
                      <button className="btn btn-danger" onClick={() => onAdminBanMemberDirect(m.id, m.display_name)}>
                        🔨 Ban All Devices + Gmail
                      </button>
                    )}
                  </div>
                  <Suspense fallback={null}>
                    <MemberRankEditorControls
                      member={m}
                      lang={lang}
                      onSetRole={onAdminSetRole}
                      onSaveRank={onAdminSaveRank}
                    />
                  </Suspense>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </>
  );
}
