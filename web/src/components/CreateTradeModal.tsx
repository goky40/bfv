import { Dispatch, FormEvent, SetStateAction } from "react";
import { FruitIcon } from "./FruitIcon";
import { formatValue } from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { TRADE_INTENTS, TradeIntentKey, getTradeIntent, intentLabel, isIntentSlug } from "../lib/tradeIntents";
import { BagEntry, BagSnapshotRow, CatalogItem, Lang } from "../lib/types";

interface CreateTradeModalProps {
  isOpen: boolean;
  lang: Lang;
  catalogMap: Map<string, CatalogItem>;
  myBag: BagSnapshotRow | null | undefined;
  usdtEgp: number;
  draftType: "trade" | "cash_sell" | "cash_buy";
  draftOffering: BagEntry[];
  draftWanting: BagEntry[];
  draftNotLooking: string[];
  draftOpenToOffers: boolean;
  draftPricingMode: "site" | "custom";
  draftCashEgp: string;
  draftNotes: string;
  draftError: string;
  draftSubmitting: boolean;
  draftBagVerifiedPreview: boolean;
  draftOfferingBfv: number;
  draftWantingBfv: number;
  draftFairCash: { fairEgp: number; fairUsdt: number };
  draftBeli: { beliOk: boolean; beliDiffPct: number };
  onClose: () => void;
  onPostListing: (e: FormEvent) => void;
  onDraftTypeChange: (t: "trade" | "cash_sell" | "cash_buy") => void;
  onDraftOpenToOffersChange: (v: boolean) => void;
  onDraftPricingModeChange: (m: "site" | "custom") => void;
  onDraftCashEgpChange: (v: string) => void;
  onDraftNotesChange: (v: string) => void;
  onSetDraftOffering: Dispatch<SetStateAction<BagEntry[]>>;
  onSetDraftWanting: Dispatch<SetStateAction<BagEntry[]>>;
  onSetDraftNotLooking: Dispatch<SetStateAction<string[]>>;
  onOpenPicker: (target: "offering" | "wanting" | "not_looking") => void;
  onToggleDraftIntent: (key: TradeIntentKey) => void;
  onAddDraftItem: (target: "offering" | "wanting" | "not_looking", it: CatalogItem, mode: "physical" | "perm") => void;
}

export function CreateTradeModal({
  isOpen,
  lang,
  catalogMap,
  myBag,
  usdtEgp,
  draftType,
  draftOffering,
  draftWanting,
  draftNotLooking,
  draftOpenToOffers,
  draftPricingMode,
  draftCashEgp,
  draftNotes,
  draftError,
  draftSubmitting,
  draftBagVerifiedPreview,
  draftOfferingBfv,
  draftWantingBfv,
  draftFairCash,
  draftBeli,
  onClose,
  onPostListing,
  onDraftTypeChange,
  onDraftOpenToOffersChange,
  onDraftPricingModeChange,
  onDraftCashEgpChange,
  onDraftNotesChange,
  onSetDraftOffering,
  onSetDraftWanting,
  onSetDraftNotLooking,
  onOpenPicker,
  onToggleDraftIntent,
  onAddDraftItem,
}: CreateTradeModalProps) {
  if (!isOpen) return null;

  return (
    <div
      className="cmd-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="picker-modal" style={{ width: "min(820px, 95vw)" }} dir={lang === "ar" ? "rtl" : "ltr"}>
        <div className="picker-head">
          <strong className="gold">➕ {t(lang, "postTradeBtn")}</strong>
          <button
            type="button"
            className="btn"
            style={{ padding: "3px 9px", fontSize: "0.78rem" }}
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <form
          onSubmit={onPostListing}
          style={{ padding: 14, overflowY: "auto", display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div className="controls-row" style={{ justifyContent: "space-between" }}>
            <div className="controls-row">
              <select
                value={draftType}
                onChange={(e) =>
                  onDraftTypeChange(e.target.value as "trade" | "cash_sell" | "cash_buy")
                }
              >
                <option value="trade">{t(lang, "typeTrade")}</option>
                <option value="cash_sell">{t(lang, "typeCashSell")}</option>
                <option value="cash_buy">{t(lang, "typeCashBuy")}</option>
              </select>

              <label className="controls-row" style={{ gap: 5 }}>
                <input
                  type="checkbox"
                  checked={draftOpenToOffers}
                  onChange={(e) => onDraftOpenToOffersChange(e.target.checked)}
                />
                ✨ {t(lang, "openToOffersPill")}
              </label>
            </div>

            {draftBagVerifiedPreview && (
              <span className="badge badge-hot">
                🛡️ {t(lang, "bagVerifiedPreview")}
              </span>
            )}
          </div>

          <div className="trade-side-box">
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
              <strong className="green">
                🟢 {t(lang, "offeringLabel")} ({draftOffering.length}/4) •{" "}
                {formatValue(draftOfferingBfv)}
              </strong>
              <button
                type="button"
                className="btn btn-primary"
                disabled={draftOffering.length >= 4}
                onClick={() => onOpenPicker("offering")}
              >
                ➕ {t(lang, "calcAddSlot")}
              </button>
            </div>

            {myBag && (myBag.items_json?.length ?? 0) > 0 && (
              <div className="controls-row" style={{ gap: 5, marginBottom: 8 }}>
                <span className="muted" style={{ fontSize: "0.76rem" }}>
                  {t(lang, "quickPickFromBag")}:
                </span>
                {myBag.items_json.slice(0, 6).map((b) => {
                  const cat = catalogMap.get(b.slug);
                  if (!cat) return null;
                  return (
                    <button
                      key={`qb-${b.slug}`}
                      type="button"
                      className="chip-btn small"
                      disabled={draftOffering.length >= 4}
                      onClick={() => onAddDraftItem("offering", cat, "physical")}
                    >
                      + {cat.name}
                    </button>
                  );
                })}
              </div>
            )}

            <div className="controls-row" style={{ gap: 6 }}>
              {draftOffering.map((x, idx) => (
                <span key={`do-${x.slug}-${idx}`} className="trade-chip">
                  <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={20} />
                  <span>
                    {x.qty > 1 ? `${x.qty}× ` : ""}
                    {x.name}
                  </span>
                  <span className={`badge ${x.mode === "perm" ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.66rem", padding: "0 5px" }}>
                    {x.mode === "perm" ? "Perm" : "Phys"}
                  </span>
                  <button
                    type="button"
                    className="btn btn-danger"
                    style={{ padding: "1px 6px", fontSize: "0.7rem" }}
                    onClick={() => onSetDraftOffering((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    ×
                  </button>
                </span>
              ))}
              {draftOffering.length === 0 && (
                <span className="muted">{t(lang, "offerNoItemsYet")}</span>
              )}
            </div>
          </div>

          {draftType === "trade" ? (
            <div className="trade-side-box">
              <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                <strong className="gold">
                  🟡 {t(lang, "lookingForLabel")} ({draftWanting.length}/4) •{" "}
                  {formatValue(draftWantingBfv)}
                </strong>
                <button
                  type="button"
                  className="btn"
                  disabled={draftWanting.length >= 4}
                  onClick={() => onOpenPicker("wanting")}
                >
                  ➕ {t(lang, "calcAddSlot")}
                </button>
              </div>
              <div className="intent-quick-row">
                <span className="muted" style={{ fontSize: "0.75rem" }}>
                  {t(lang, "quickIntentTokensLabel")}:
                </span>
                {TRADE_INTENTS.map((meta) => {
                  const selected = draftWanting.some((x) => x.slug === meta.slug);
                  return (
                    <button
                      key={meta.slug}
                      type="button"
                      className={`intent-quick-btn ${meta.toneClass} ${selected ? "active" : ""}`}
                      disabled={!selected && draftWanting.length >= 4}
                      onClick={() => onToggleDraftIntent(meta.key)}
                    >
                      <span>{meta.icon}</span>
                      <span>{intentLabel(meta, lang)}</span>
                    </button>
                  );
                })}
              </div>
              <div className="controls-row" style={{ gap: 6, alignItems: "center" }}>
                {draftWanting.map((x, idx) => {
                  const intent = getTradeIntent(x.slug);
                  if (intent) {
                    return (
                      <div
                        key={`dw-${x.slug}-${idx}`}
                        className={`intent-token-badge draft ${intent.toneClass}`}
                      >
                        <span className="intent-circle">{intent.icon}</span>
                        <span className="intent-label">{intentLabel(intent, lang)}</span>
                        <button
                          type="button"
                          className="intent-remove-btn"
                          onClick={() =>
                            onSetDraftWanting((prev) => prev.filter((_, i) => i !== idx))
                          }
                        >
                          ×
                        </button>
                      </div>
                    );
                  }
                  return (
                    <span key={`dw-${x.slug}-${idx}`} className="trade-chip">
                      <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={20} />
                      <span>
                        {x.qty > 1 ? `${x.qty}× ` : ""}
                        {x.name}
                      </span>
                      <span className={`badge ${x.mode === "perm" ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.66rem", padding: "0 5px" }}>
                        {x.mode === "perm" ? "Perm" : "Phys"}
                      </span>
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ padding: "1px 6px", fontSize: "0.7rem" }}
                        onClick={() => onSetDraftWanting((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        ×
                      </button>
                    </span>
                  );
                })}
                {draftWanting.length === 0 && (
                  <span className="muted">{t(lang, "wantOptionalHint")}</span>
                )}
              </div>
            </div>
          ) : (
            <div className="controls-row">
              <select
                value={draftPricingMode}
                onChange={(e) => onDraftPricingModeChange(e.target.value as "site" | "custom")}
              >
                <option value="site">{t(lang, "priceModeSite")}</option>
                <option value="custom">{t(lang, "priceModeCustom")}</option>
              </select>
              {draftPricingMode === "site" ? (
                <span className="badge badge-hot">
                  🏷️ {draftFairCash.fairEgp.toFixed(1)} EGP (${draftFairCash.fairUsdt.toFixed(2)})
                </span>
              ) : (
                <>
                  <input
                    className="input"
                    type="number"
                    step="0.5"
                    placeholder={t(lang, "offerCashEgpPh")}
                    value={draftCashEgp}
                    onChange={(e) => onDraftCashEgpChange(e.target.value)}
                  />
                  {draftCashEgp && usdtEgp > 0 && (
                    <span className="muted">
                      (${(Number(draftCashEgp) / usdtEgp).toFixed(2)} USDT)
                    </span>
                  )}
                </>
              )}
            </div>
          )}

          <div className="controls-row" style={{ justifyContent: "space-between" }}>
            <div className="controls-row" style={{ gap: 6 }}>
              <span className="muted">🚫 {t(lang, "notLookingForLabel")}:</span>
              {draftNotLooking.map((slug) => (
                <button
                  key={`nl-${slug}`}
                  type="button"
                  className="btn"
                  style={{ padding: "2px 8px", fontSize: "0.76rem" }}
                  onClick={() => onSetDraftNotLooking((prev) => prev.filter((s) => s !== slug))}
                >
                  {catalogMap.get(slug)?.name || slug} ×
                </button>
              ))}
            </div>
            <button
              type="button"
              className="btn"
              style={{ fontSize: "0.78rem" }}
              onClick={() => onOpenPicker("not_looking")}
            >
              + {t(lang, "addNotLookingBtn")}
            </button>
          </div>

          {draftType === "trade" &&
            draftWanting.some((x) => !isIntentSlug(x.slug)) && (
            <div className={`calc-beli-banner ${draftBeli.beliOk ? "ok" : "warn"}`}>
              {draftBeli.beliOk
                ? `✅ ${t(lang, "calcBeliValid")}`
                : `⚠️ ${t(lang, "calcBeliInvalid")} (${draftBeli.beliDiffPct.toFixed(1)}% > 40%)`}
            </div>
          )}

          <textarea
            className="input"
            rows={2}
            maxLength={240}
            placeholder={t(lang, "offerNotePh")}
            value={draftNotes}
            onChange={(e) => onDraftNotesChange(e.target.value)}
          />

          {draftError && <div className="banner-ban">{draftError}</div>}

          <div className="controls-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={onClose}>
              {t(lang, "cancelBtn")}
            </button>
            <button type="submit" className="btn btn-green" disabled={draftSubmitting}>
              {draftSubmitting ? "..." : `✅ ${t(lang, "postTradeBtn")}`}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
