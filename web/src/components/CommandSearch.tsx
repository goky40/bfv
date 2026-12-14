import { useEffect, useMemo, useRef, useState } from "react";
import { FruitIcon } from "./FruitIcon";
import { TabId } from "../hooks/useHashRoute";
import { formatValue } from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { CatalogItem, Lang } from "../lib/types";

type CommandOption =
  | {
      kind: "page";
      id: string;
      label: string;
      sub: string;
      route: string;
    }
  | {
      kind: "item";
      id: string;
      item: CatalogItem;
    };

export function CommandSearch({
  lang,
  catalog,
  canAdmin,
  onNavigate,
  onSelectItem,
}: {
  lang: Lang;
  catalog: CatalogItem[];
  canAdmin: boolean;
  onNavigate: (
    routeOrTab: string | TabId,
    queryParams?: Record<string, string | number | null | undefined>
  ) => void;
  onSelectItem: (item: CatalogItem) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  const pages = useMemo<CommandOption[]>(() => {
    const base: CommandOption[] = [
      { kind: "page", id: "pg-catalog", label: t(lang, "tabCatalog"), sub: "#/value-list", route: "/value-list" },
      { kind: "page", id: "pg-stock", label: t(lang, "tabStock"), sub: "#/stock", route: "/stock" },
      { kind: "page", id: "pg-calc", label: t(lang, "tabCalculator"), sub: "#/calculator", route: "/calculator" },
      { kind: "page", id: "pg-trades", label: t(lang, "tabSellers"), sub: "#/trades", route: "/trades" },
      { kind: "page", id: "pg-bags", label: t(lang, "tabBags"), sub: "#/bags", route: "/bags" },
      { kind: "page", id: "pg-chat", label: t(lang, "tabChat"), sub: "#/chat", route: "/chat" },
      { kind: "page", id: "pg-safety", label: t(lang, "tabSafety"), sub: "#/safety", route: "/safety" },
    ];
    if (canAdmin) {
      base.push({ kind: "page", id: "pg-admin", label: t(lang, "tabAdmin"), sub: "#/admin", route: "/admin" });
    }
    return base;
  }, [lang, canAdmin]);

  const results = useMemo<CommandOption[]>(() => {
    const q = query.trim().toLowerCase();
    const matchedPages = pages.filter((p) => {
      if (p.kind !== "page") return false;
      if (!q) return true;
      return p.label.toLowerCase().includes(q) || p.sub.toLowerCase().includes(q);
    });

    const matchedItems: CommandOption[] = catalog
      .filter((it) => {
        if (!q) return false;
        return (
          it.name.toLowerCase().includes(q) ||
          it.slug.toLowerCase().includes(q) ||
          (it.arabic_name || "").toLowerCase().includes(q) ||
          it.category.toLowerCase().includes(q)
        );
      })
      .slice(0, 12)
      .map((item) => ({
        kind: "item",
        id: `it-${item.slug}`,
        item,
      }));

    if (!q) {
      const topFruits = catalog.slice(0, 6).map((item) => ({
        kind: "item" as const,
        id: `top-${item.slug}`,
        item,
      }));
      return [...matchedPages, ...topFruits];
    }
    return [...matchedItems, ...matchedPages];
  }, [query, pages, catalog]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  function activateOption(opt: CommandOption) {
    if (opt.kind === "page") {
      onNavigate(opt.route);
    } else {
      onSelectItem(opt.item);
    }
    setOpen(false);
  }

  function handleInputKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIdx((idx) => (results.length ? (idx + 1) % results.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIdx((idx) => (results.length ? (idx - 1 + results.length) % results.length : 0));
    } else if (e.key === "Enter" && results[activeIdx]) {
      e.preventDefault();
      activateOption(results[activeIdx]);
    }
  }

  useEffect(() => {
    const el = listRef.current?.querySelector(`[data-cmd-idx="${activeIdx}"]`);
    if (el instanceof HTMLElement) {
      el.scrollIntoView({ block: "nearest" });
    }
  }, [activeIdx]);

  return (
    <>
      <button
        type="button"
        className="cmd-trigger-btn"
        onClick={() => setOpen(true)}
        title={t(lang, "cmdSearchTrigger")}
      >
        <span>🔍 {t(lang, "cmdSearchShort")}</span>
        <kbd className="cmd-kbd">Ctrl+K</kbd>
      </button>

      {open && (
        <div
          className="cmd-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <div className="cmd-modal" dir={lang === "ar" ? "rtl" : "ltr"}>
            <div className="cmd-input-row">
              <span>🔍</span>
              <input
                ref={inputRef}
                className="cmd-input"
                placeholder={t(lang, "cmdSearchPh")}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={handleInputKeyDown}
              />
              <button
                type="button"
                className="btn"
                style={{ padding: "3px 8px", fontSize: "0.75rem" }}
                onClick={() => setOpen(false)}
              >
                Esc
              </button>
            </div>

            <div className="cmd-results" ref={listRef}>
              {results.length === 0 ? (
                <div className="muted" style={{ padding: 14, textAlign: "center" }}>
                  {t(lang, "noMatchingItems")}
                </div>
              ) : (
                results.map((opt, idx) => {
                  const isActive = idx === activeIdx;
                  if (opt.kind === "page") {
                    return (
                      <button
                        key={opt.id}
                        data-cmd-idx={idx}
                        type="button"
                        className={`cmd-row ${isActive ? "active" : ""}`}
                        onMouseEnter={() => setActiveIdx(idx)}
                        onClick={() => activateOption(opt)}
                      >
                        <strong>{opt.label}</strong>
                        <span className="muted" style={{ fontSize: "0.78rem" }}>
                          {opt.sub}
                        </span>
                      </button>
                    );
                  }
                  const it = opt.item;
                  return (
                    <button
                      key={opt.id}
                      data-cmd-idx={idx}
                      type="button"
                      className={`cmd-row ${isActive ? "active" : ""}`}
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => activateOption(opt)}
                    >
                      <div className="controls-row" style={{ gap: 8, flexWrap: "nowrap" }}>
                        <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={22} />
                        <strong>{it.name}</strong>
                        {it.arabic_name && <span className="muted">({it.arabic_name})</span>}
                      </div>
                      <span className="gold" style={{ fontSize: "0.82rem" }}>
                        {formatValue(it.physical_value)} • D{it.demand}/10
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
