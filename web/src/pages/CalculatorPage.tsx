import { useEffect, useMemo, useRef, useState } from "react";
import { FruitIcon } from "../components/FruitIcon";
import { ItemPickerModal } from "../components/ItemPickerModal";
import { buildHashUrl, TabId } from "../hooks/useHashRoute";
import {
  CalcSlotItem,
  computeMixedBeliCheckAndFiller,
  evaluateTradeWFL,
  formatValue,
  isSpecialCatalogItem,
  itemValueForMode,
  TradeVerdict,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { CatalogItem, Lang } from "../lib/types";

const MAX_SLOTS = 4;

function encodeSlotsParam(slots: CalcSlotItem[]): string {
  return slots
    .map((s) => `${s.slug}:${s.mode === "perm" ? "m" : "p"}`)
    .join(",");
}

function decodeSlotsParam(
  raw: string | null,
  catalogMap: Map<string, CatalogItem>
): CalcSlotItem[] {
  if (!raw) return [];
  const out: CalcSlotItem[] = [];
  for (const part of raw.split(",")) {
    const trimmed = part.trim().toLowerCase();
    if (!trimmed) continue;
    const [rawSlug, rawMode] = trimmed.split(":");
    const slug = (rawSlug || "").trim();
    if (!slug) continue;
    if (catalogMap.size > 0 && !catalogMap.has(slug)) continue;
    const it = catalogMap.get(slug);
    const mode: "physical" | "perm" =
      rawMode === "m" && (!it || (!isSpecialCatalogItem(it) && it.perm_value > 0))
        ? "perm"
        : "physical";
    out.push({ slug, mode, qty: 1 });
    if (out.length >= MAX_SLOTS) break;
  }
  return out;
}

function verdictBadgeMeta(verdict: TradeVerdict): { cls: string; labelKey: string } {
  switch (verdict) {
    case "BIG_WIN":
      return { cls: "verdict-win", labelKey: "verdictBigWin" };
    case "WIN":
      return { cls: "verdict-win", labelKey: "verdictWin" };
    case "SMALL_WIN":
      return { cls: "verdict-win", labelKey: "verdictSmallWin" };
    case "FAIR":
      return { cls: "verdict-fair", labelKey: "verdictFair" };
    case "SMALL_LOSS":
      return { cls: "verdict-loss", labelKey: "verdictSmallLoss" };
    case "LOSS":
      return { cls: "verdict-loss", labelKey: "verdictLoss" };
    case "BIG_LOSS":
      return { cls: "verdict-loss", labelKey: "verdictBigLoss" };
  }
}

export function CalculatorPage({
  lang,
  catalog,
  catalogMap,
  kitsuneBfv,
  anchorEgp,
  usdtEgp,
  routeQuery,
  onNavigate,
}: {
  lang: Lang;
  catalog: CatalogItem[];
  catalogMap: Map<string, CatalogItem>;
  kitsuneBfv: number;
  anchorEgp: number;
  usdtEgp: number;
  routeQuery: URLSearchParams;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
}) {
  const [giveSlots, setGiveSlots] = useState<CalcSlotItem[]>(() =>
    decodeSlotsParam(routeQuery.get("g"), catalogMap)
  );
  const [getSlots, setGetSlots] = useState<CalcSlotItem[]>(() =>
    decodeSlotsParam(routeQuery.get("t"), catalogMap)
  );
  const [pickerSide, setPickerSide] = useState<"give" | "get" | null>(null);
  const [copiedNotice, setCopiedNotice] = useState(false);

  const hydratedRef = useRef(false);
  const qString = routeQuery.toString();

  // Hydrate slots when URL query changes or once catalog arrives
  useEffect(() => {
    if (catalogMap.size === 0) return;

    const gParam = routeQuery.get("g");
    const tParam = routeQuery.get("t");
    const addSlug = (routeQuery.get("add") || "").trim().toLowerCase();

    let nextGive = gParam ? decodeSlotsParam(gParam, catalogMap) : giveSlots;
    const nextGet = tParam ? decodeSlotsParam(tParam, catalogMap) : getSlots;

    if (!hydratedRef.current && !gParam && !tParam && !addSlug) {
      hydratedRef.current = true;
      return;
    }

    if (gParam !== null || !hydratedRef.current) {
      if (gParam !== null) nextGive = decodeSlotsParam(gParam, catalogMap);
    }
    if (tParam !== null) {
      setGetSlots(nextGet);
    }

    if (addSlug && catalogMap.has(addSlug)) {
      const targetGive = nextGive.length < MAX_SLOTS
        ? [...nextGive, { slug: addSlug, mode: "physical" as const, qty: 1 }]
        : nextGive;
      setGiveSlots(targetGive);
      if (tParam !== null) setGetSlots(nextGet);
      hydratedRef.current = true;
      // Clean ?add= so Back/refresh won't keep re-appending
      const syncedHash = buildHashUrl("/calculator", {
        g: encodeSlotsParam(targetGive),
        t: encodeSlotsParam(nextGet),
      });
      window.history.replaceState(null, "", syncedHash);
      return;
    }

    if (gParam !== null) setGiveSlots(nextGive);
    hydratedRef.current = true;
  }, [catalogMap, qString]);

  function syncUrlToSlots(nextGive: CalcSlotItem[], nextGet: CalcSlotItem[]) {
    const nextHash = buildHashUrl("/calculator", {
      g: encodeSlotsParam(nextGive),
      t: encodeSlotsParam(nextGet),
    });
    if (window.location.hash !== nextHash) {
      window.history.replaceState(null, "", nextHash);
    }
  }

  function updateSlots(nextGive: CalcSlotItem[], nextGet: CalcSlotItem[]) {
    setGiveSlots(nextGive);
    setGetSlots(nextGet);
    syncUrlToSlots(nextGive, nextGet);
  }

  function handleAddToSide(side: "give" | "get", item: CatalogItem, mode: "physical" | "perm") {
    const cleanMode: "physical" | "perm" = isSpecialCatalogItem(item) ? "physical" : mode;
    const entry: CalcSlotItem = { slug: item.slug, mode: cleanMode, qty: 1 };
    if (side === "give") {
      if (giveSlots.length >= MAX_SLOTS) return;
      updateSlots([...giveSlots, entry], getSlots);
    } else {
      if (getSlots.length >= MAX_SLOTS) return;
      updateSlots(giveSlots, [...getSlots, entry]);
    }
  }

  function handleRemoveSlot(side: "give" | "get", index: number) {
    if (side === "give") {
      updateSlots(giveSlots.filter((_, i) => i !== index), getSlots);
    } else {
      updateSlots(giveSlots, getSlots.filter((_, i) => i !== index));
    }
  }

  function handleToggleSlotMode(side: "give" | "get", index: number) {
    const updater = (arr: CalcSlotItem[]) =>
      arr.map((s, i) => {
        if (i !== index) return s;
        const cat = catalogMap.get(s.slug);
        if (!cat || isSpecialCatalogItem(cat) || cat.perm_value <= 0) return s;
        return { ...s, mode: s.mode === "physical" ? "perm" : "physical" } as CalcSlotItem;
      });
    if (side === "give") updateSlots(updater(giveSlots), getSlots);
    else updateSlots(giveSlots, updater(getSlots));
  }

  function handleSwapSides() {
    updateSlots(getSlots, giveSlots);
  }

  function handleClearAll() {
    updateSlots([], []);
  }

  async function handleCopyShareLink() {
    syncUrlToSlots(giveSlots, getSlots);
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopiedNotice(true);
      window.setTimeout(() => setCopiedNotice(false), 2500);
    } catch {
      // Clipboard blocked in non-HTTPS contexts
    }
  }

  function handlePostAsTrade() {
    onNavigate("/trades", {
      draft_g: encodeSlotsParam(giveSlots),
      draft_t: encodeSlotsParam(getSlots),
    });
  }

  const evalRes = useMemo(
    () =>
      evaluateTradeWFL(
        giveSlots,
        getSlots,
        catalogMap,
        kitsuneBfv,
        anchorEgp,
        usdtEgp
      ),
    [giveSlots, getSlots, catalogMap, kitsuneBfv, anchorEgp, usdtEgp]
  );

  const beliCheck = useMemo(
    () => computeMixedBeliCheckAndFiller(giveSlots, getSlots, catalogMap),
    [giveSlots, getSlots, catalogMap]
  );

  const verdictMeta = verdictBadgeMeta(evalRes.verdict);
  const clampedMeterPct = Math.max(0, Math.min(100, 50 + evalRes.diffPct));
  const hasAnyItems = giveSlots.length > 0 || getSlots.length > 0;

  function renderSidePanel(side: "give" | "get", slots: CalcSlotItem[]) {
    const isGive = side === "give";
    const totalBfv = isGive ? evalRes.giveBfv : evalRes.getBfv;
    const totalCashEgp = isGive ? evalRes.giveEgp : evalRes.getEgp;
    const totalCashUsdt = isGive ? evalRes.giveUsdt : evalRes.getUsdt;
    const totalBeli = isGive ? beliCheck.beliGive : beliCheck.beliGet;
    const avgDemand = isGive ? evalRes.giveDemand : evalRes.getDemand;

    return (
      <div className={`calc-side-panel ${isGive ? "give" : "get"}`}>
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <h4 style={{ margin: 0 }} className={isGive ? "amber" : "green"}>
            {isGive ? t(lang, "calcYouGive") : t(lang, "calcYouGet")}
          </h4>
          <span className="badge badge-neutral">
            {slots.length}/{MAX_SLOTS}
          </span>
        </div>

        <div className="calc-slots-grid">
          {Array.from({ length: MAX_SLOTS }).map((_, idx) => {
            const slot = slots[idx];
            if (!slot) {
              return (
                <button
                  key={`empty-${side}-${idx}`}
                  type="button"
                  className="calc-slot empty"
                  onClick={() => setPickerSide(side)}
                >
                  <span className="calc-plus">+</span>
                  <span className="muted" style={{ fontSize: "0.78rem" }}>
                    {t(lang, "calcAddSlot")}
                  </span>
                </button>
              );
            }

            const cat = catalogMap.get(slot.slug);
            const val = cat ? itemValueForMode(cat, slot.mode) : 0;
            const canTogglePerm =
              Boolean(cat) && !isSpecialCatalogItem(cat!) && (cat?.perm_value ?? 0) > 0;
            const itemBeli = slot.mode === "perm" ? 0 : cat?.beli_price || 0;

            return (
              <div key={`slot-${side}-${idx}-${slot.slug}`} className="calc-slot filled">
                <button
                  type="button"
                  className="calc-remove-btn"
                  title="Remove"
                  onClick={() => handleRemoveSlot(side, idx)}
                >
                  ×
                </button>

                <div className="controls-row" style={{ gap: 8, flexWrap: "nowrap", minWidth: 0 }}>
                  <FruitIcon
                    slug={slot.slug}
                    name={cat?.name || slot.slug}
                    iconUrl={cat?.icon_url}
                    size={36}
                  />
                  <div style={{ minWidth: 0 }}>
                    <div className="vl-item-name" style={{ fontSize: "0.9rem" }}>
                      {cat?.name || slot.slug}
                    </div>
                    {cat?.arabic_name && (
                      <div className="muted" style={{ fontSize: "0.72rem" }}>
                        {cat.arabic_name}
                      </div>
                    )}
                  </div>
                </div>

                <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 6 }}>
                  <strong className="gold" style={{ fontSize: "0.95rem" }}>
                    {val > 0 ? formatValue(val) : "—"}
                  </strong>
                  <button
                    type="button"
                    disabled={!canTogglePerm}
                    className={`badge ${
                      slot.mode === "perm" ? "badge-gold" : "badge-neutral"
                    } ${canTogglePerm ? "clickable" : ""}`}
                    style={{ cursor: canTogglePerm ? "pointer" : "default" }}
                    onClick={() => handleToggleSlotMode(side, idx)}
                    title={canTogglePerm ? t(lang, "calcToggleModeHint") : undefined}
                  >
                    {slot.mode === "perm" ? "Perm" : "Physical"}
                  </button>
                </div>

                <div className="muted" style={{ fontSize: "0.72rem", marginTop: 2 }}>
                  Beli: {itemBeli > 0 ? `$${formatValue(itemBeli)}` : "$0"}
                </div>
              </div>
            );
          })}
        </div>

        <div className="calc-side-totals">
          <div>
            <span className="muted">BFV:</span>{" "}
            <strong className="gold">{formatValue(totalBfv)}</strong>
          </div>
          <div>
            <span className="muted">Cash:</span>{" "}
            <strong>
              {totalCashEgp > 0
                ? `${totalCashEgp.toFixed(1)} EGP ($${totalCashUsdt.toFixed(2)})`
                : "—"}
            </strong>
          </div>
          <div>
            <span className="muted">Beli:</span>{" "}
            <strong>${formatValue(totalBeli)}</strong>
          </div>
          <div>
            <span className="muted">{t(lang, "calcAvgDemand")}:</span>{" "}
            <strong>{avgDemand > 0 ? `${avgDemand.toFixed(1)}/10` : "—"}</strong>
          </div>
        </div>
      </div>
    );
  }

  return (
    <>
      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0 }} className="gold">
              {t(lang, "calcProTitle")}
            </h3>
            <div className="muted">{t(lang, "calcProSub")}</div>
          </div>

          <div className="controls-row">
            <button type="button" className="btn" onClick={handleSwapSides}>
              ⇄ {t(lang, "calcSwapBtn")}
            </button>
            <button type="button" className="btn btn-danger" onClick={handleClearAll}>
              🧹 {t(lang, "calcClearBtn")}
            </button>
            <button type="button" className="btn" onClick={handleCopyShareLink}>
              🔗 {copiedNotice ? t(lang, "calcLinkCopied") : t(lang, "calcCopyLinkBtn")}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!hasAnyItems}
              onClick={handlePostAsTrade}
            >
              🏪 {t(lang, "calcPostTradeBtn")}
            </button>
          </div>
        </div>

        <div className="calc-board">
          {renderSidePanel("give", giveSlots)}
          {renderSidePanel("get", getSlots)}
        </div>
      </section>

      <section className="card">
        <div className="calc-verdict-box">
          <div className="controls-row" style={{ justifyContent: "space-between", width: "100%" }}>
            <div className="controls-row" style={{ gap: 10 }}>
              <span className={`calc-verdict-pill ${verdictMeta.cls}`}>
                {t(lang, verdictMeta.labelKey)}
              </span>
              <strong style={{ fontSize: "1.1rem" }}>
                {evalRes.diffPct >= 0 ? "+" : ""}
                {evalRes.diffPct.toFixed(1)}%
              </strong>
            </div>

            <div className="gold" style={{ fontWeight: 800, fontSize: "1.05rem" }}>
              {t(lang, "calcFlipProfit")}:{" "}
              <span className={evalRes.diffBfv >= 0 ? "green" : "red"}>
                {evalRes.diffBfv >= 0 ? "+" : "-"}
                {formatValue(Math.abs(evalRes.diffBfv))} BFV
              </span>
              {kitsuneBfv > 0 && anchorEgp > 0 && (
                <span className="muted" style={{ fontWeight: 600, marginInlineStart: 8 }}>
                  ({evalRes.diffEgp >= 0 ? "+" : ""}
                  {evalRes.diffEgp.toFixed(1)} EGP /{" "}
                  {evalRes.diffUsdt >= 0 ? "+" : "-"}$
                  {Math.abs(evalRes.diffUsdt).toFixed(2)})
                </span>
              )}
            </div>
          </div>

          <div className="calc-meter-track">
            <div className="calc-meter-center" />
            <div
              className="calc-meter-pointer"
              style={{ left: `${clampedMeterPct}%` }}
            />
          </div>

          <div className="calc-compare-strip">
            <div>
              <span className="muted">{t(lang, "calcGiveDemand")}:</span>{" "}
              <strong>{evalRes.giveDemand.toFixed(1)}/10</strong>
            </div>
            <div>
              <span className="muted">{t(lang, "calcGetDemand")}:</span>{" "}
              <strong>{evalRes.getDemand.toFixed(1)}/10</strong>
            </div>
            <div>
              <span className="muted">{t(lang, "calcGiveTotal")}:</span>{" "}
              <strong>{formatValue(evalRes.giveBfv)}</strong>
            </div>
            <div>
              <span className="muted">{t(lang, "calcGetTotal")}:</span>{" "}
              <strong>{formatValue(evalRes.getBfv)}</strong>
            </div>
          </div>
        </div>

        <div
          className={`calc-beli-banner ${beliCheck.beliOk ? "ok" : "warn"}`}
          style={{ marginTop: 12 }}
        >
          {beliCheck.beliOk ? (
            <div className="controls-row" style={{ justifyContent: "space-between" }}>
              <span>
                ✅{" "}
                {beliCheck.bypassReason === "perm_or_special"
                  ? t(lang, "calcBeliBypassed")
                  : `${t(lang, "calcBeliValid")} (${beliCheck.beliDiffPct.toFixed(1)}% ≤ 40%)`}
              </span>
              <span className="muted">
                Beli: ${formatValue(beliCheck.beliGive)} vs ${formatValue(beliCheck.beliGet)}
              </span>
            </div>
          ) : (
            <div>
              <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                <strong>
                  ⚠️ {t(lang, "calcBeliInvalid")} ({beliCheck.beliDiffPct.toFixed(1)}% &gt; 40%) —{" "}
                  {beliCheck.lowerSide === "give"
                    ? t(lang, "calcSideGiveNeedsBeli")
                    : t(lang, "calcSideGetNeedsBeli")}{" "}
                  +${formatValue(beliCheck.minBeliNeeded)} Beli
                </strong>
                <span className="muted">
                  Beli: ${formatValue(beliCheck.beliGive)} vs ${formatValue(beliCheck.beliGet)}
                </span>
              </div>

              {beliCheck.suggestedFillers.length > 0 && (
                <div className="controls-row" style={{ gap: 8 }}>
                  <span className="muted">{t(lang, "calcSuggestedFillers")}:</span>
                  {(beliCheck.lowerSide === "give" ? giveSlots.length : getSlots.length) >= MAX_SLOTS ? (
                    <span className="amber">{t(lang, "calcSlotsFullFillerHint")}</span>
                  ) : (
                    beliCheck.suggestedFillers.map((f) => (
                      <button
                        key={f.item.slug}
                        type="button"
                        className="btn btn-green"
                        style={{ padding: "5px 10px", fontSize: "0.82rem" }}
                        onClick={() =>
                          handleAddToSide(beliCheck.lowerSide!, f.item, "physical")
                        }
                      >
                        <FruitIcon
                          slug={f.item.slug}
                          name={f.item.name}
                          iconUrl={f.item.icon_url}
                          size={18}
                        />{" "}
                        + {f.item.name} (${formatValue(f.beliPrice)} Beli /{" "}
                        {formatValue(f.physicalValue)} BFV)
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      <ItemPickerModal
        isOpen={pickerSide !== null}
        onClose={() => setPickerSide(null)}
        catalog={catalog}
        lang={lang}
        onSelect={(item, mode) => {
          if (pickerSide) handleAddToSide(pickerSide, item, mode);
        }}
        allowPermToggle={true}
        defaultMode="physical"
        title={
          pickerSide === "give"
            ? t(lang, "calcPickGiveTitle")
            : t(lang, "calcPickGetTitle")
        }
      />
    </>
  );
}
