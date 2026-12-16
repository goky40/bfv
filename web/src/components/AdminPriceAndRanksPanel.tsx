import { useEffect, useMemo, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { FruitIcon, StyledUserName } from "./FruitIcon";
import { computeBfvFromEgp, computeBfvFromUsdt, computeCashValuation, formatValue } from "../lib/bfvMath";
import { RSPS_RANK_PRESETS } from "../lib/ranks";
import { supabase } from "../lib/supabase";
import { AdminMemberRow, CatalogItem, Lang, PriceChangeRequestRow } from "../lib/types";

type DraftRow = {
  physical_value: string;
  physical_value_egp: string;
  physical_value_usdt: string;
  perm_value: string;
  demand: string;
  trend: string;
  icon_url: string;
};

const TRENDS = ["Overpaid", "Doing Well", "Recovering", "Fluctuating", "Stable", "Underpaid", "Declining", "Lowering"];

export function FullCatalogPriceEditorPanel({
  lang,
  catalog,
  anchorEgp,
  usdtEgp,
  kitsuneBfv,
  isVerifiedAdmin,
  canProposePrices,
  session,
  callHubApi,
  getBrowserSoftSignal,
  onReloadPublicData,
  onStatusNotice,
}: {
  lang: Lang;
  catalog: CatalogItem[];
  anchorEgp: number;
  usdtEgp: number;
  kitsuneBfv: number;
  isVerifiedAdmin: boolean;
  canProposePrices: boolean;
  session: Session;
  callHubApi: <T = Record<string, unknown>>(action: string, payload: Record<string, unknown>, activeSession: Session | null) => Promise<T>;
  getBrowserSoftSignal: () => Promise<string>;
  onReloadPublicData: () => void;
  onStatusNotice: (msg: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [catFilter, setCatFilter] = useState("ALL");
  const [drafts, setDrafts] = useState<Record<string, DraftRow>>({});
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const [requests, setRequests] = useState<PriceChangeRequestRow[]>([]);
  const [ownRequests, setOwnRequests] = useState<PriceChangeRequestRow[]>([]);
  const [reqFilter, setReqFilter] = useState<"pending" | "all">("pending");
  const [reviewNote, setReviewNote] = useState("");

  async function loadPriceRequests() {
    if (isVerifiedAdmin) {
      try {
        const fp = await getBrowserSoftSignal();
        const res = await callHubApi<{ ok: boolean; requests?: PriceChangeRequestRow[] }>(
          "admin_list_price_requests",
          { status: reqFilter, web_fp: fp },
          session
        );
        setRequests(res.requests ?? []);
      } catch (err) {
        onStatusNotice(String(err));
      }
    } else if (canProposePrices) {
      const { data } = await supabase
        .from("price_change_requests")
        .select("*")
        .eq("requester_id", session.user.id)
        .order("created_at", { ascending: false })
        .limit(30);
      setOwnRequests((data as PriceChangeRequestRow[]) ?? []);
    }
  }

  useEffect(() => {
    loadPriceRequests();
  }, [isVerifiedAdmin, canProposePrices, reqFilter, session.user.id]);

  const filteredCatalog = useMemo(() => {
    const q = search.trim().toLowerCase();
    return catalog.filter((c) => {
      if (catFilter !== "ALL" && c.category !== catFilter) return false;
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || c.slug.toLowerCase().includes(q);
    });
  }, [catalog, search, catFilter]);

  function getRowVal(c: CatalogItem): DraftRow {
    const cv = computeCashValuation(c.physical_value ?? 0, kitsuneBfv, anchorEgp, usdtEgp);
    return (
      drafts[c.slug] ?? {
        physical_value: String(c.physical_value ?? 0),
        physical_value_egp: String(cv.fairEgp > 0 ? cv.fairEgp.toFixed(1) : ""),
        physical_value_usdt: String(cv.fairUsdt > 0 ? cv.fairUsdt.toFixed(2) : ""),
        perm_value: String(c.perm_value ?? 0),
        demand: String(c.demand ?? 5),
        trend: c.trend || "Stable",
        icon_url: c.icon_url || "",
      }
    );
  }

  function updateDraft(c: CatalogItem, patch: Partial<DraftRow>) {
    const cur = getRowVal(c);
    setDrafts((prev) => ({
      ...prev,
      [c.slug]: { ...cur, ...patch },
    }));
  }

  function handlePhysicalBfvChange(c: CatalogItem, rawVal: string) {
    if (rawVal.trim() === "") {
      updateDraft(c, { physical_value: "", physical_value_egp: "", physical_value_usdt: "" });
      return;
    }
    const bfv = Math.max(0, Number(rawVal) || 0);
    const cv = computeCashValuation(bfv, kitsuneBfv, anchorEgp, usdtEgp);
    updateDraft(c, {
      physical_value: rawVal,
      physical_value_egp: cv.fairEgp > 0 ? cv.fairEgp.toFixed(1) : "",
      physical_value_usdt: cv.fairUsdt > 0 ? cv.fairUsdt.toFixed(2) : "",
    });
  }

  function handlePhysicalEgpChange(c: CatalogItem, rawVal: string) {
    if (rawVal.trim() === "") {
      updateDraft(c, { physical_value: "", physical_value_egp: "", physical_value_usdt: "" });
      return;
    }
    const egp = Math.max(0, Number(rawVal) || 0);
    const bfv = Math.round(computeBfvFromEgp(egp, kitsuneBfv, anchorEgp));
    const cv = computeCashValuation(bfv, kitsuneBfv, anchorEgp, usdtEgp);
    updateDraft(c, {
      physical_value: String(bfv),
      physical_value_egp: rawVal,
      physical_value_usdt: cv.fairUsdt > 0 ? cv.fairUsdt.toFixed(2) : "",
    });
  }

  function handlePhysicalUsdtChange(c: CatalogItem, rawVal: string) {
    if (rawVal.trim() === "") {
      updateDraft(c, { physical_value: "", physical_value_egp: "", physical_value_usdt: "" });
      return;
    }
    const usdt = Math.max(0, Number(rawVal) || 0);
    const bfv = Math.round(computeBfvFromUsdt(usdt, kitsuneBfv, anchorEgp, usdtEgp));
    const cv = computeCashValuation(bfv, kitsuneBfv, anchorEgp, usdtEgp);
    updateDraft(c, {
      physical_value: String(bfv),
      physical_value_egp: cv.fairEgp > 0 ? cv.fairEgp.toFixed(1) : "",
      physical_value_usdt: rawVal,
    });
  }

  const changedItems = useMemo(() => {
    const out: Array<{ item: CatalogItem; draft: DraftRow }> = [];
    for (const c of catalog) {
      const d = drafts[c.slug];
      if (!d) continue;
      const pPhys = Math.max(0, Number(d.physical_value) || 0);
      const pPhysEgp = Math.max(0, Number(d.physical_value_egp) || 0);
      const pPhysUsdt = Math.max(0, Number(d.physical_value_usdt) || 0);
      const pPerm = Math.max(0, Number(d.perm_value) || 0);
      const pDem = Math.max(0, Math.min(10, Number(d.demand) || 0));
      const pTrend = d.trend.trim() || "Stable";
      if (
        pPhys !== (c.physical_value ?? 0) ||
        pPerm !== (c.perm_value ?? 0) ||
        pDem !== (c.demand ?? 5) ||
        pTrend !== (c.trend || "Stable")
      ) {
        out.push({ item: c, draft: d });
      }
    }
    return out;
  }, [catalog, drafts]);

  async function submitRows(rowsToSend: Array<{ item: CatalogItem; draft: DraftRow }>) {
    if (rowsToSend.length === 0 || busy) return;
    setBusy(true);
    try {
      const payloadItems = rowsToSend.map(({ item, draft }) => ({
        slug: item.slug,
        physical_value: Math.max(0, Number(draft.physical_value) || 0),
        physical_value_egp: Math.max(0, Number(draft.physical_value_egp) || 0),
        physical_value_usdt: Math.max(0, Number(draft.physical_value_usdt) || 0),
        perm_value: Math.max(0, Number(draft.perm_value) || 0),
        demand: Math.max(0, Math.min(10, Number(draft.demand) || 0)),
        trend: draft.trend.trim() || "Stable",
        reason: reason.trim(),
      }));

      if (isVerifiedAdmin) {
        const fp = await getBrowserSoftSignal();
        await callHubApi("admin_update_catalog", { items: payloadItems, web_fp: fp }, session);
        onStatusNotice(
          lang === "ar"
            ? `✓ تم تحديث أسعار ${payloadItems.length} عنصر مباشرةً على الموقع!`
            : `✓ Updated ${payloadItems.length} catalog item(s) live!`
        );
        setDrafts((prev) => {
          const next = { ...prev };
          for (const p of payloadItems) delete next[p.slug];
          return next;
        });
        onReloadPublicData();
      } else {
        await callHubApi(
          "submit_price_change_request",
          { items: payloadItems, reason: reason.trim() },
          session
        );
        onStatusNotice(
          lang === "ar"
            ? `📨 تم إرسال ${payloadItems.length} طلب تعديل سعر إلى الأدمن للموافقة!`
            : `📨 Sent ${payloadItems.length} price change request(s) to Admin for approval!`
        );
        setDrafts((prev) => {
          const next = { ...prev };
          for (const p of payloadItems) delete next[p.slug];
          return next;
        });
        loadPriceRequests();
      }
    } catch (err) {
      onStatusNotice(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleReview(reqRow: PriceChangeRequestRow, decision: "approved" | "rejected") {
    if (!isVerifiedAdmin || busy) return;
    setBusy(true);
    try {
      const fp = await getBrowserSoftSignal();
      await callHubApi(
        "admin_review_price_request",
        {
          request_id: reqRow.id,
          decision,
          review_note: reviewNote.trim(),
          web_fp: fp,
        },
        session
      );
      onStatusNotice(
        decision === "approved"
          ? `✅ Approved ${reqRow.item_name} from ${reqRow.requester_name} — catalog updated!`
          : `❌ Rejected ${reqRow.item_name} request from ${reqRow.requester_name}.`
      );
      setReviewNote("");
      loadPriceRequests();
      if (decision === "approved") onReloadPublicData();
    } catch (err) {
      onStatusNotice(String(err));
    } finally {
      setBusy(false);
    }
  }

  const pendingCount = requests.filter((r) => r.status === "pending").length;

  return (
    <>
      {isVerifiedAdmin && (
        <section className="card">
          <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <h3 style={{ margin: 0 }} className="gold">
              {lang === "ar"
                ? `📬 طلبات تعديل الأسعار من المشرفين (${pendingCount} معلّق)`
                : `📬 Moderator Price Approval Queue (${pendingCount} Pending)`}
            </h3>
            <div className="controls-row" style={{ gap: 6 }}>
              <button
                type="button"
                className={`btn ${reqFilter === "pending" ? "btn-primary" : ""}`}
                onClick={() => setReqFilter("pending")}
              >
                {lang === "ar" ? "المعلّق فقط" : "Pending"}
              </button>
              <button
                type="button"
                className={`btn ${reqFilter === "all" ? "btn-primary" : ""}`}
                onClick={() => setReqFilter("all")}
              >
                {lang === "ar" ? "الكل" : "All"}
              </button>
              <button type="button" className="btn" onClick={loadPriceRequests}>
                🔄
              </button>
            </div>
          </div>

          <input
            className="input"
            style={{ width: "100%", marginBottom: 10 }}
            placeholder={lang === "ar" ? "ملاحظة اختيارية للقبول أو الرفض..." : "Optional approval / rejection note..."}
            value={reviewNote}
            onChange={(e) => setReviewNote(e.target.value)}
          />

          {requests.length === 0 ? (
            <div className="muted">
              {lang === "ar" ? "لا توجد طلبات تعديل أسعار حالياً." : "No price change requests found."}
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {requests.map((r) => {
                const catItem = catalog.find((c) => c.slug === r.slug);
                return (
                  <div
                    key={r.id}
                    className="card"
                    style={{ marginBottom: 0, background: "var(--card-alt)", padding: "10px 12px" }}
                  >
                    <div className="controls-row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                      <div className="controls-row" style={{ gap: 8 }}>
                        <FruitIcon slug={r.slug} name={r.item_name} iconUrl={catItem?.icon_url} size={26} />
                        <div>
                          <strong>
                            #{r.id} • {r.item_name}
                          </strong>
                          <div className="muted" style={{ fontSize: "0.78rem" }}>
                            {lang === "ar" ? "المرسل:" : "Requested by:"}{" "}
                            <StyledUserName
                              name={r.requester_name}
                              profile={{
                                site_role: r.requester_role,
                                rank_badge: r.requester_rank_badge,
                                name_color: r.requester_name_color,
                                name_glow: r.requester_name_glow,
                                rank_title: r.requester_rank_title,
                              }}
                              lang={lang}
                              showTitle
                            />
                            {r.requester_email ? ` (${r.requester_email})` : ""} •{" "}
                            {new Date(r.created_at).toLocaleString()}
                          </div>
                        </div>
                      </div>
                      <span
                        className={`badge ${
                          r.status === "approved" ? "badge-hot" : r.status === "rejected" ? "badge-warn" : "badge-gold"
                        }`}
                      >
                        {r.status.toUpperCase()}
                      </span>
                    </div>

                    <div className="controls-row" style={{ marginTop: 8, gap: 12, flexWrap: "wrap", fontSize: "0.86rem" }}>
                      <span>
                        Phys: <span className="muted">{formatValue(r.old_physical)}</span> →{" "}
                        <strong className="green">{formatValue(r.new_physical)}</strong>
                      </span>
                      <span>
                        Perm: <span className="muted">{formatValue(r.old_perm)}</span> →{" "}
                        <strong className="gold">{formatValue(r.new_perm)}</strong>
                      </span>
                      <span>
                        Demand: <span className="muted">{r.old_demand}</span> → <strong>{r.new_demand}</strong>
                      </span>
                      <span>
                        Trend: <span className="muted">{r.old_trend}</span> → <strong>{r.new_trend}</strong>
                      </span>
                    </div>
                    {r.reason && (
                      <div className="muted" style={{ marginTop: 4, fontSize: "0.82rem" }}>
                        💬 {r.reason}
                      </div>
                    )}

                    {r.status === "pending" && (
                      <div className="controls-row" style={{ marginTop: 8, gap: 8 }}>
                        <button
                          type="button"
                          className="btn btn-green"
                          disabled={busy}
                          onClick={() => handleReview(r, "approved")}
                        >
                          {lang === "ar" ? "✅ موافقة وتطبيق السعر" : "✅ Approve & Apply"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger"
                          disabled={busy}
                          onClick={() => handleReview(r, "rejected")}
                        >
                          {lang === "ar" ? "❌ رفض" : "❌ Reject"}
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {!isVerifiedAdmin && canProposePrices && ownRequests.length > 0 && (
        <section className="card">
          <h3 style={{ marginTop: 0 }} className="gold">
            {lang === "ar" ? "📋 حالة طلباتك المرسلة للأدمن" : "📋 Your Submitted Price Requests"}
          </h3>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {ownRequests.slice(0, 10).map((r) => (
              <div key={r.id} className="controls-row" style={{ justifyContent: "space-between", fontSize: "0.85rem" }}>
                <span>
                  #{r.id} <strong>{r.item_name}</strong>: Phys {formatValue(r.old_physical)} → {formatValue(r.new_physical)} | Perm{" "}
                  {formatValue(r.new_perm)}
                </span>
                <span className={`badge ${r.status === "approved" ? "badge-hot" : r.status === "rejected" ? "badge-warn" : "badge-gold"}`}>
                  {r.status.toUpperCase()}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="card">
        <div className="controls-row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
          <h3 style={{ margin: 0 }} className="gold">
            {isVerifiedAdmin
              ? lang === "ar"
                ? `📊 جدول تعديل أسعار الموقع بالكامل (${catalog.length} عنصر)`
                : `📊 Full Site Price Editor (${catalog.length} Items)`
              : lang === "ar"
              ? `📊 اقتراح تعديل الأسعار (يتطلب موافقة الأدمن)`
              : `📊 Price Mod Editor (Requires Admin Approval)`}
          </h3>
          {changedItems.length > 0 && (
            <button
              type="button"
              className="btn btn-green"
              disabled={busy}
              onClick={() => submitRows(changedItems)}
            >
              {isVerifiedAdmin
                ? lang === "ar"
                  ? `💾 حفظ كل المعدّل (${changedItems.length})`
                  : `💾 Save All Modified (${changedItems.length})`
                : lang === "ar"
                ? `📨 إرسال ${changedItems.length} طلب للأدمن`
                : `📨 Submit ${changedItems.length} to Admin`}
            </button>
          )}
        </div>

        <div className="controls-row" style={{ gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
          <input
            className="input"
            style={{ flex: 1, minWidth: 180 }}
            placeholder={lang === "ar" ? "🔍 ابحث باسم الفاكهة أو العنصر..." : "🔍 Search fruit or item..."}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
            <option value="ALL">{lang === "ar" ? "كل الفئات" : "All Categories"}</option>
            <option value="Fruits">Fruits</option>
            <option value="Skins">Skins</option>
            <option value="Limiteds">Limiteds</option>
            <option value="Gamepasses">Gamepasses</option>
          </select>
          {!isVerifiedAdmin && (
            <input
              className="input"
              style={{ flex: 1, minWidth: 200 }}
              placeholder={lang === "ar" ? "سبب التعديل (يصل للأدمن مع الطلب)..." : "Reason for change (shown to Admin)..."}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          )}
        </div>

        <div style={{ overflowX: "auto", maxHeight: 460 }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.86rem" }}>
            <thead>
              <tr style={{ textAlign: "start", borderBottom: "1px solid #2b3852", color: "#ffd666" }}>
                <th style={{ padding: "6px 8px" }}>{lang === "ar" ? "العنصر" : "Item"}</th>
                <th style={{ padding: "6px 8px" }}>Physical</th>
                <th style={{ padding: "6px 8px" }}>EGP</th>
                <th style={{ padding: "6px 8px" }}>USDT</th>
                <th style={{ padding: "6px 8px" }}>Perm</th>
                <th style={{ padding: "6px 8px" }}>Demand</th>
                <th style={{ padding: "6px 8px" }}>Trend</th>
                <th style={{ padding: "6px 8px" }}>{lang === "ar" ? "إجراء" : "Action"}</th>
              </tr>
            </thead>
            <tbody>
              {filteredCatalog.map((c) => {
                const d = getRowVal(c);
                const isDirty =
                  (Number(d.physical_value) || 0) !== (c.physical_value ?? 0) ||
                  (Number(d.perm_value) || 0) !== (c.perm_value ?? 0) ||
                  (Number(d.demand) || 0) !== (c.demand ?? 5) ||
                  d.trend !== (c.trend || "Stable");
                return (
                  <tr
                    key={c.slug}
                    style={{
                      borderBottom: "1px solid #1e283c",
                      background: isDirty ? "rgba(255, 208, 0, 0.08)" : undefined,
                    }}
                  >
                    <td style={{ padding: "6px 8px", whiteSpace: "nowrap" }}>
                      <div className="controls-row" style={{ gap: 6 }}>
                        <FruitIcon slug={c.slug} name={c.name} iconUrl={c.icon_url} size={22} />
                        <div>
                          <strong>{c.name}</strong>
                          <div className="muted" style={{ fontSize: "0.72rem" }}>
                            {c.category} • {formatValue(c.physical_value)}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <input
                        type="number"
                        className="input"
                        style={{ width: 112 }}
                        value={d.physical_value}
                        onChange={(e) => handlePhysicalBfvChange(c, e.target.value)}
                      />
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <input
                        type="number"
                        className="input"
                        style={{ width: 100 }}
                        step="0.1"
                        value={d.physical_value_egp}
                        onChange={(e) => handlePhysicalEgpChange(c, e.target.value)}
                      />
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <input
                        type="number"
                        className="input"
                        style={{ width: 100 }}
                        step="0.01"
                        value={d.physical_value_usdt}
                        onChange={(e) => handlePhysicalUsdtChange(c, e.target.value)}
                      />
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <input
                        type="number"
                        className="input"
                        style={{ width: 112 }}
                        value={d.perm_value}
                        onChange={(e) => updateDraft(c, { perm_value: e.target.value })}
                      />
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <input
                        type="number"
                        className="input"
                        style={{ width: 62 }}
                        min={0}
                        max={10}
                        value={d.demand}
                        onChange={(e) => updateDraft(c, { demand: e.target.value })}
                      />
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <select value={d.trend} onChange={(e) => updateDraft(c, { trend: e.target.value })}>
                        {TRENDS.map((tr) => (
                          <option key={tr} value={tr}>
                            {tr}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td style={{ padding: "4px 6px" }}>
                      <button
                        type="button"
                        className={`btn ${isDirty ? "btn-green" : ""}`}
                        disabled={!isDirty || busy}
                        onClick={() => submitRows([{ item: c, draft: d }])}
                      >
                        {isVerifiedAdmin ? "💾" : "📨"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

export function MemberRankEditorControls({
  member,
  lang,
  onSaveRank,
  onSetRole,
}: {
  member: AdminMemberRow;
  lang: Lang;
  onSaveRank: (m: AdminMemberRow, badge: string, color: string, glow: boolean, title: string) => void;
  onSetRole: (m: AdminMemberRow, role: "member" | "price_mod" | "mod") => void;
}) {
  const [open, setOpen] = useState(false);
  const [badge, setBadge] = useState(member.rank_badge || "");
  const [color, setColor] = useState(member.name_color || "");
  const [glow, setGlow] = useState(member.name_glow !== false);
  const [title, setTitle] = useState(member.rank_title || "");

  return (
    <div style={{ marginTop: 8 }}>
      <div className="controls-row" style={{ gap: 6, flexWrap: "wrap" }}>
        {member.site_role !== "admin" && (
          <select
            value={member.site_role || "member"}
            onChange={(e) => onSetRole(member, e.target.value as "member" | "price_mod" | "mod")}
          >
            <option value="member">{lang === "ar" ? "👤 عضو عادي (Member)" : "👤 Member"}</option>
            <option value="price_mod">{lang === "ar" ? "📊 مشرف أسعار (Price Mod)" : "📊 Price Mod (Needs Approval)"}</option>
            <option value="mod">{lang === "ar" ? "🛡️ مشرف شات وأسعار (Mod)" : "🛡️ Full Mod"}</option>
          </select>
        )}
        <button type="button" className="btn btn-primary" onClick={() => setOpen((v) => !v)}>
          {lang === "ar" ? "🎨 الرتبة والأيقونة واللون" : "🎨 Rank Badge & Color"}
        </button>
      </div>

      {open && (
        <div style={{ marginTop: 8, padding: 8, background: "#0b1019", borderRadius: 6, border: "1px solid #2b3852" }}>
          <div style={{ marginBottom: 6, fontSize: "0.84rem" }}>
            Preview:{" "}
            <StyledUserName
              name={member.display_name}
              profile={{
                site_role: member.site_role,
                rank_badge: badge,
                name_color: color,
                name_glow: glow,
                rank_title: title,
              }}
              lang={lang}
              showTitle
            />
          </div>
          <div className="controls-row" style={{ gap: 6, flexWrap: "wrap" }}>
            <select
              value={badge}
              onChange={(e) => {
                const next = e.target.value;
                setBadge(next);
                const p = RSPS_RANK_PRESETS.find((x) => x.key === next);
                if (p) {
                  setColor(p.color);
                  if (!title) setTitle(p.defaultTitle);
                }
              }}
            >
              <option value="">{lang === "ar" ? "— بدون أيقونة مخصصة —" : "— Auto / Default Role —"}</option>
              {RSPS_RANK_PRESETS.map((p) => (
                <option key={p.key} value={p.key}>
                  {lang === "ar" ? p.labelAr : p.label}
                </option>
              ))}
            </select>
            <input
              type="color"
              value={/^#[0-9a-fA-F]{6}$/.test(color) ? color : "#ffffff"}
              onChange={(e) => setColor(e.target.value)}
              title="Name Color"
            />
            <input
              className="input"
              style={{ width: 90 }}
              placeholder="#ff8c1a"
              value={color}
              onChange={(e) => setColor(e.target.value)}
            />
            <label className="muted" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <input type="checkbox" checked={glow} onChange={(e) => setGlow(e.target.checked)} />
              Glow
            </label>
            <input
              className="input"
              style={{ width: 130 }}
              placeholder={lang === "ar" ? "اللقب (مثل Super Donator)" : "Title (e.g. Super Donator)"}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <button
              type="button"
              className="btn btn-green"
              onClick={() => {
                onSaveRank(member, badge, color, glow, title);
                setOpen(false);
              }}
            >
              💾 Save
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
