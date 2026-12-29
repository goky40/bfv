import { FormEvent } from "react";
import { Session } from "@supabase/supabase-js";
import { t } from "../lib/i18n";
import { Lang, ProfileRow, ScamReportRow, ScammerBlacklistRow } from "../lib/types";

interface SafetyPageProps {
  lang: Lang;
  session: Session | null;
  banState: { banned: boolean; reason: string };
  canModerate: boolean;
  isAdmin: boolean;
  isAdminDevice: boolean;
  lookupInput: string;
  lookupResult: string | null;
  blacklist: ScammerBlacklistRow[];
  profiles: Record<string, ProfileRow>;
  reports: ScamReportRow[];
  reportAccusedId: string;
  reportReason: string;
  reportDetails: string;
  reportEvidenceUrl: string;
  walletTargetUid: string;
  walletDeltaEgp: string;
  walletDeltaUsdt: string;
  walletNote: string;
  onLookupInputChange: (val: string) => void;
  onCheckScammerId: (e: FormEvent) => void;
  onReportAccusedChange: (val: string) => void;
  onReportReasonChange: (val: string) => void;
  onReportDetailsChange: (val: string) => void;
  onReportEvidenceChange: (val: string) => void;
  onSubmitReport: (e: FormEvent) => void;
  onAdminBan: (rep: ScamReportRow) => void;
  onWalletTargetChange: (val: string) => void;
  onWalletDeltaEgpChange: (val: string) => void;
  onWalletDeltaUsdtChange: (val: string) => void;
  onWalletNoteChange: (val: string) => void;
  onAdminAdjustWallet: (e: FormEvent) => void;
}

export function SafetyPage({
  lang,
  session,
  banState,
  canModerate,
  isAdmin,
  isAdminDevice,
  lookupInput,
  lookupResult,
  blacklist,
  profiles,
  reports,
  reportAccusedId,
  reportReason,
  reportDetails,
  reportEvidenceUrl,
  walletTargetUid,
  walletDeltaEgp,
  walletDeltaUsdt,
  walletNote,
  onLookupInputChange,
  onCheckScammerId,
  onReportAccusedChange,
  onReportReasonChange,
  onReportDetailsChange,
  onReportEvidenceChange,
  onSubmitReport,
  onAdminBan,
  onWalletTargetChange,
  onWalletDeltaEgpChange,
  onWalletDeltaUsdtChange,
  onWalletNoteChange,
  onAdminAdjustWallet,
}: SafetyPageProps) {
  return (
    <>
      <section className="card">
        <h3 style={{ marginTop: 0 }} className="gold">
          {t(lang, "safetyTitle")}
        </h3>
        <form onSubmit={onCheckScammerId} className="controls-row">
          <input
            className="input"
            style={{ flex: 1, minWidth: 240 }}
            placeholder={t(lang, "lookupPh")}
            value={lookupInput}
            onChange={(e) => onLookupInputChange(e.target.value)}
          />
          <button className="btn btn-primary" type="submit">
            {t(lang, "checkBtn")}
          </button>
        </form>
        {lookupResult && <div style={{ marginTop: 10, fontWeight: 700 }}>{lookupResult}</div>}

        {blacklist.length > 0 && (
          <div style={{ marginTop: 14 }}>
            <strong className="red">Confirmed Blacklisted Roblox IDs:</strong>
            <div className="controls-row" style={{ marginTop: 6 }}>
              {blacklist.slice(0, 20).map((b) => (
                <span key={b.roblox_user_id} className="badge badge-warn">
                  ID {b.roblox_user_id} ({b.roblox_username || "Unknown"}) — {b.reason}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      {session && !banState.banned && (
        <section className="card">
          <h3 style={{ marginTop: 0 }} className="gold">
            {t(lang, "reportTitle")}
          </h3>
          <p className="muted">{t(lang, "reportPolicy")}</p>
          <form onSubmit={onSubmitReport} className="controls-row">
            <select value={reportAccusedId} onChange={(e) => onReportAccusedChange(e.target.value)}>
              <option value="">Select Accused Member...</option>
              {Object.values(profiles)
                .filter((p) => p.id !== session.user.id)
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name} {p.roblox_username ? `(${p.roblox_username})` : ""}
                  </option>
                ))}
            </select>
            <select value={reportReason} onChange={(e) => onReportReasonChange(e.target.value)}>
              <option value="Fake Value / Bait Switch">Fake Value / Bait Switch</option>
              <option value="Cash Payment Scam">Cash Payment Scam</option>
              <option value="Phishing Link">Phishing Link</option>
              <option value="Fake Bag / Impersonation">Fake Bag / Impersonation</option>
            </select>
            <input
              className="input"
              placeholder="Screenshot / video proof URL..."
              value={reportEvidenceUrl}
              onChange={(e) => onReportEvidenceChange(e.target.value)}
            />
            <input
              className="input"
              style={{ flex: 1, minWidth: 220 }}
              placeholder="Exact trade/chat details..."
              value={reportDetails}
              onChange={(e) => onReportDetailsChange(e.target.value)}
            />
            <button className="btn btn-danger" type="submit">
              {t(lang, "submitReportBtn")}
            </button>
          </form>
        </section>
      )}

      {canModerate && (
        <section className="card">
          <h3 style={{ marginTop: 0 }} className="red">
            {t(lang, "adminCourtTitle")}
          </h3>
          {reports.map((rep) => {
            const accused = profiles[rep.accused_id];
            return (
              <div key={rep.id} className="chat-msg" style={{ marginBottom: 8 }}>
                <div className="controls-row" style={{ justifyContent: "space-between" }}>
                  <strong>
                    Report #{rep.id} vs {accused?.display_name || rep.accused_id} ({rep.reason})
                  </strong>
                  <span className="badge badge-warn">{rep.status}</span>
                </div>
                <p className="muted" style={{ margin: "4px 0" }}>
                  {rep.details}
                </p>
                {rep.status !== "ban_applied" && (
                  <button className="btn btn-danger" onClick={() => onAdminBan(rep)}>
                    {t(lang, "banAllBtn")}
                  </button>
                )}
              </div>
            );
          })}

          <h3 style={{ marginTop: 18 }} className="gold">
            {t(lang, "adminWalletTitle")}
          </h3>
          {isAdmin && isAdminDevice && (
            <form onSubmit={onAdminAdjustWallet} className="controls-row">
              <select value={walletTargetUid} onChange={(e) => onWalletTargetChange(e.target.value)}>
                <option value="">Select Member...</option>
                {Object.values(profiles).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name} ({Number(p.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(p.wallet_usdt ?? 0).toFixed(2)})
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
                placeholder="Note (e.g. Deposit / Trade Credit)..."
                value={walletNote}
                onChange={(e) => onWalletNoteChange(e.target.value)}
              />
              <button className="btn btn-green" type="submit">
                {t(lang, "applyWalletBtn")}
              </button>
            </form>
          )}
        </section>
      )}
    </>
  );
}
