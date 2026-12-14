import { useEffect, useMemo, useRef, useState } from "react";
import { FruitIcon } from "./FruitIcon";
import {
  formatValue,
  isSpecialCatalogItem,
  itemValueForMode,
  trendColorClass,
} from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { CatalogItem, Lang } from "../lib/types";

const PICKER_CATEGORIES = ["ALL", "Fruits", "Skins", "Limiteds", "Gamepasses"] as const;

export function ItemPickerModal({
  isOpen,
  onClose,
  catalog,
  lang,
  onSelect,
  allowPermToggle = true,
  defaultMode = "physical",
  title,
}: {
  isOpen: boolean;
  onClose: () => void;
  catalog: CatalogItem[];
  lang: Lang;
  onSelect: (item: CatalogItem, mode: "physical" | "perm") => void;
  allowPermToggle?: boolean;
  defaultMode?: "physical" | "perm";
  title?: string;
}) {
  const [query, setQuery] = useState("");
  const [catFilter, setCatFilter] = useState<string>("ALL");
  const [mode, setMode] = useState<"physical" | "perm">(defaultMode);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!isOpen) return;
    setQuery("");
    setCatFilter("ALL");
    setMode(defaultMode);
    const tid = window.setTimeout(() => inputRef.current?.focus(), 20);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onCloseRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(tid);
      window.removeEventListener("keydown", onKeyDown);
    };
    // Only reset modal filters when transitioning open state
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return catalog
      .filter((it) => {
        if (catFilter !== "ALL" && it.category !== catFilter) return false;
        if (mode === "perm" && !isSpecialCatalogItem(it) && it.perm_value <= 0) {
          return false;
        }
        if (!q) return true;
        return (
          it.name.toLowerCase().includes(q) ||
          it.slug.toLowerCase().includes(q) ||
          (it.arabic_name || "").toLowerCase().includes(q)
        );
      })
      .sort((a, b) => {
        const va = itemValueForMode(a, isSpecialCatalogItem(a) ? "physical" : mode);
        const vb = itemValueForMode(b, isSpecialCatalogItem(b) ? "physical" : mode);
        return vb - va || a.name.localeCompare(b.name);
      });
  }, [catalog, query, catFilter, mode]);

  if (!isOpen) return null;

  return (
    <div
      className="cmd-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="picker-modal" dir={lang === "ar" ? "rtl" : "ltr"}>
        <div className="picker-head">
          <strong className="gold">{title || t(lang, "pickerTitle")}</strong>
          <button
            type="button"
            className="btn"
            style={{ padding: "3px 9px", fontSize: "0.78rem" }}
            onClick={onClose}
          >
            ✕ Esc
          </button>
        </div>

        <div className="picker-controls">
          <input
            ref={inputRef}
            className="input"
            style={{ width: "100%" }}
            placeholder={t(lang, "searchFruitPh")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />

          <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 8 }}>
            <div className="controls-row" style={{ gap: 5 }}>
              {PICKER_CATEGORIES.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  className={`chip-btn small ${catFilter === cat ? "active" : ""}`}
                  onClick={() => setCatFilter(cat)}
                >
                  {cat === "ALL" ? t(lang, "allCategories") : cat}
                </button>
              ))}
            </div>

            {allowPermToggle && (
              <div className="segmented-toggle">
                <button
                  type="button"
                  className={`seg-btn ${mode === "physical" ? "active" : ""}`}
                  onClick={() => setMode("physical")}
                >
                  {t(lang, "modePhysical")}
                </button>
                <button
                  type="button"
                  className={`seg-btn ${mode === "perm" ? "active" : ""}`}
                  onClick={() => setMode("perm")}
                >
                  {t(lang, "modePerm")}
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="picker-grid">
          {filtered.length === 0 ? (
            <div className="muted" style={{ gridColumn: "1 / -1", textAlign: "center", padding: 24 }}>
              {t(lang, "noMatchingItems")}
            </div>
          ) : (
            filtered.map((it) => {
              const special = isSpecialCatalogItem(it);
              const effectiveMode: "physical" | "perm" = special ? "physical" : mode;
              const val = itemValueForMode(it, effectiveMode);
              const demand =
                effectiveMode === "perm" && (it.perm_demand ?? 0) > 0
                  ? it.perm_demand!
                  : it.demand;

              return (
                <button
                  key={`${it.slug}-${effectiveMode}`}
                  type="button"
                  className="picker-item-btn"
                  onClick={() => {
                    onSelect(it, effectiveMode);
                    onClose();
                  }}
                >
                  <div className="controls-row" style={{ gap: 8, flexWrap: "nowrap", minWidth: 0 }}>
                    <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={32} />
                    <div style={{ minWidth: 0, textAlign: "start" }}>
                      <div className="vl-item-name" style={{ fontSize: "0.88rem" }}>
                        {it.name}
                      </div>
                      {it.arabic_name && (
                        <div className="muted" style={{ fontSize: "0.74rem" }}>
                          {it.arabic_name}
                        </div>
                      )}
                    </div>
                  </div>
                  <div style={{ textAlign: "end", flexShrink: 0 }}>
                    <div className="gold" style={{ fontWeight: 800, fontSize: "0.9rem" }}>
                      {val > 0 ? formatValue(val) : "—"}
                    </div>
                    <div className="controls-row" style={{ gap: 4, justifyContent: "flex-end" }}>
                      <span className="muted" style={{ fontSize: "0.72rem" }}>
                        D{demand}/10
                      </span>
                      {effectiveMode === "perm" && !special ? (
                        <span className="badge badge-gold" style={{ fontSize: "0.66rem", padding: "1px 5px" }}>
                          Perm
                        </span>
                      ) : (
                        <span className={`badge ${trendColorClass(it.trend)}`} style={{ fontSize: "0.66rem", padding: "1px 5px" }}>
                          {it.category}
                        </span>
                      )}
                    </div>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
