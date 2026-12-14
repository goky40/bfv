import { FormEvent, useEffect, useMemo, useState } from "react";
import { buildOfferCardPayload } from "../hooks/useTradesHub";
import { FruitIcon } from "./FruitIcon";
import { ItemPickerModal } from "./ItemPickerModal";
import { validateUserTextForScamLinks } from "../lib/antiScam";
import {
  formatValue,
  isSpecialCatalogItem,
  itemValueForMode,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { supabase } from "../lib/supabase";
import {
  BagEntry,
  CatalogItem,
  Lang,
  MarketListingRow,
  TradeOfferRow,
} from "../lib/types";

export function MakeOfferModal({
  isOpen,
  onClose,
  listing,
  catalog,
  catalogMap,
  currentUserId,
  usdtEgp,
  lang,
  onSubmitOffer,
  onOpenDm,
}: {
  isOpen: boolean;
  onClose: () => void;
  listing: MarketListingRow | null;
  catalog: CatalogItem[];
  catalogMap: Map<string, CatalogItem>;
  currentUserId: string | null;
  usdtEgp: number;
  lang: Lang;
  onSubmitOffer: (params: {
    listingId: number;
    offeredItems: BagEntry[];
    offeredBfv: number;
    cashOfferEgp: number | null;
    cashOfferUsdt: number | null;
    note: string;
    dmRoomKey: string;
  }) => Promise<{ ok: boolean; error?: string; offer?: TradeOfferRow }>;
  onOpenDm?: (sellerId: string) => void;
}) {
  const [items, setItems] = useState<BagEntry[]>([]);
  const [cashEgp, setCashEgp] = useState("");
  const [cashUsdt, setCashUsdt] = useState("");
  const [note, setNote] = useState("");
  const [sendDmCard, setSendDmCard] = useState(true);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen || !listing) return;
    setItems([]);
    setCashEgp("");
    setCashUsdt("");
    setNote("");
    setSendDmCard(true);
    setErrorMsg("");
  }, [isOpen, listing?.id]);

  const offeredBfv = useMemo(() => {
    let sum = 0;
    for (const entry of items) {
      const cat = catalogMap.get(entry.slug);
      if (!cat) continue;
      const m: "physical" | "perm" =
        entry.mode === "perm" && !isSpecialCatalogItem(cat) ? "perm" : "physical";
      sum += itemValueForMode(cat, m) * Math.max(1, entry.qty || 1);
    }
    return sum;
  }, [items, catalogMap]);

  if (!isOpen || !listing) return null;

  function buildDmKey(u1: string, u2: string): string {
    return u1 < u2 ? `dm:${u1}:${u2}` : `dm:${u2}:${u1}`;
  }

  function handleAddPickedItem(it: CatalogItem, mode: "physical" | "perm") {
    if (items.length >= 4) return;
    const m: "physical" | "perm" = isSpecialCatalogItem(it) ? "physical" : mode;
    const unitBfv = itemValueForMode(it, m);
    setItems((prev) => [
      ...prev,
      {
        slug: it.slug,
        name: it.name,
        category: it.category,
        qty: 1,
        unit_bfv: unitBfv,
        mode: m,
      },
    ]);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!listing) return;
    setErrorMsg("");

    const linkCheck = validateUserTextForScamLinks(note);
    if (!linkCheck.safe) {
      setErrorMsg(
        lang === "ar"
          ? `⚠️ ممنوع نشر روابط مشبوهة أو غير موثّقة (${linkCheck.blockedDomains.join(", ")}). يُسمح فقط بـ roblox.com و bloxfruitsvalues.com.`
          : `⚠️ ${linkCheck.reason}`
      );
      return;
    }

    const egpNum = cashEgp.trim() ? Number(cashEgp) : null;
    const usdtNum = cashUsdt.trim() ? Number(cashUsdt) : null;

    if (items.length === 0 && !egpNum && !usdtNum) {
      setErrorMsg(t(lang, "offerNeedItemOrCash"));
      return;
    }

    setSubmitting(true);
    try {
      const dmRoom = currentUserId ? buildDmKey(currentUserId, listing.seller_id) : "";
      const res = await onSubmitOffer({
        listingId: listing.id,
        offeredItems: items,
        offeredBfv,
        cashOfferEgp: egpNum !== null && Number.isFinite(egpNum) ? egpNum : null,
        cashOfferUsdt: usdtNum !== null && Number.isFinite(usdtNum) ? usdtNum : null,
        note,
        dmRoomKey: dmRoom,
      });
      if (!res.ok) {
        setErrorMsg(res.error || "Failed to submit offer.");
        return;
      }
      if (sendDmCard && currentUserId && dmRoom && res.offer) {
        const card = buildOfferCardPayload(res.offer, listing);
        const dmText = note.trim()
          ? `🤝 New Offer on #${listing.id}: ${note.trim()}`
          : `🤝 Sent Trade Offer #${res.offer.id} on Listing #${listing.id}`;
        await supabase.from("chat_messages").insert({
          room_key: dmRoom,
          sender_id: currentUserId,
          body: dmText.slice(0, 780),
          offer_card_json: card,
        });
        onClose();
        onOpenDm?.(listing.seller_id);
        return;
      }
      onClose();
    } finally {
      setSubmitting(false);
    }
  }

  const askingBfv = listing.wanting_bfv || listing.offering_bfv || 0;
  const diffBfv = offeredBfv - askingBfv;

  return (
    <div
      className="cmd-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="picker-modal" dir={lang === "ar" ? "rtl" : "ltr"}>
        <div className="picker-head">
          <strong className="gold">
            🤝 {t(lang, "makeOfferTitle")} #{listing.id}
          </strong>
          <button
            type="button"
            className="btn"
            style={{ padding: "3px 9px", fontSize: "0.78rem" }}
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <form onSubmit={handleSubmit} style={{ padding: 14, overflowY: "auto", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="calc-side-totals">
            <div>
              <span className="muted">{t(lang, "yourOfferBfv")}:</span>{" "}
              <strong className="gold">{formatValue(offeredBfv)}</strong>
            </div>
            <div>
              <span className="muted">{t(lang, "listingAskBfv")}:</span>{" "}
              <strong>{askingBfv > 0 ? formatValue(askingBfv) : "Open"}</strong>
              {askingBfv > 0 && offeredBfv > 0 && (
                <span className={diffBfv >= 0 ? "green" : "amber"} style={{ marginInlineStart: 6 }}>
                  ({diffBfv >= 0 ? "+" : "-"}
                  {formatValue(Math.abs(diffBfv))})
                </span>
              )}
            </div>
          </div>

          <div>
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
              <strong>{t(lang, "offerPickItemsLabel")} ({items.length}/4)</strong>
              <button
                type="button"
                className="btn btn-primary"
                disabled={items.length >= 4}
                onClick={() => setPickerOpen(true)}
              >
                ➕ {t(lang, "calcAddSlot")}
              </button>
            </div>

            {items.length === 0 ? (
              <div className="muted">{t(lang, "offerNoItemsYet")}</div>
            ) : (
              <div className="controls-row" style={{ gap: 6 }}>
                {items.map((it, idx) => (
                  <span key={`${it.slug}-${idx}`} className="trade-chip">
                    <FruitIcon
                      slug={it.slug}
                      name={it.name}
                      iconUrl={catalogMap.get(it.slug)?.icon_url}
                      size={20}
                    />
                    <span>{it.name}</span>
                    <span className={`badge ${it.mode === "perm" ? "badge-gold" : "badge-neutral"}`} style={{ fontSize: "0.66rem", padding: "0 5px" }}>
                      {it.mode === "perm" ? "Perm" : "Phys"}
                    </span>
                    <button
                      type="button"
                      className="btn btn-danger"
                      style={{ padding: "1px 6px", fontSize: "0.7rem" }}
                      onClick={() => setItems((prev) => prev.filter((_, i) => i !== idx))}
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="controls-row">
            <input
              className="input"
              type="number"
              step="0.5"
              min={0}
              style={{ flex: 1, minWidth: 140 }}
              placeholder={t(lang, "offerCashEgpPh")}
              value={cashEgp}
              onChange={(e) => {
                const v = e.target.value;
                setCashEgp(v);
                if (v && usdtEgp > 0 && Number.isFinite(Number(v))) {
                  setCashUsdt((Number(v) / usdtEgp).toFixed(2));
                }
              }}
            />
            <input
              className="input"
              type="number"
              step="0.1"
              min={0}
              style={{ flex: 1, minWidth: 140 }}
              placeholder={t(lang, "offerCashUsdtPh")}
              value={cashUsdt}
              onChange={(e) => setCashUsdt(e.target.value)}
            />
          </div>

          <textarea
            className="input"
            rows={2}
            maxLength={240}
            placeholder={t(lang, "offerNotePh")}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />

          <label className="controls-row" style={{ gap: 6, fontSize: "0.86rem" }}>
            <input
              type="checkbox"
              checked={sendDmCard}
              onChange={(e) => setSendDmCard(e.target.checked)}
            />
            💬 {t(lang, "alsoSendDmCard")}
          </label>

          {errorMsg && <div className="banner-ban">{errorMsg}</div>}

          <div className="controls-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={onClose}>
              {t(lang, "cancelBtn")}
            </button>
            <button type="submit" className="btn btn-green" disabled={submitting}>
              {submitting ? "..." : `✅ ${t(lang, "submitOfferBtn")}`}
            </button>
          </div>
        </form>
      </div>

      <ItemPickerModal
        isOpen={pickerOpen}
        onClose={() => setPickerOpen(false)}
        catalog={catalog}
        lang={lang}
        onSelect={handleAddPickedItem}
        allowPermToggle={true}
        defaultMode="physical"
        title={t(lang, "offerPickItemsLabel")}
      />
    </div>
  );
}
