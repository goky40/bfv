"""Natural-language instruction parser (Arabic/English) and human-readable error summarizer."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .models import ARABIC_FRUIT_ALIASES, normalize_name

_KNOWN_ERROR_EXPLANATIONS: list[tuple[str, str]] = [
    ("OverlayState.__init__", "تعارض مؤقت أثناء التحديث السريع لملفات الواجهة (مُصلح في النسخة الحالية)."),
    ("_active_economy_overrides", "تشغيل قديم قبل إتمام تهيئة إعدادات اقتصاد الحساب (مُصلح)."),
    ("_is_overlay_busy", "إعادة تحميل سريعة أثناء تعديل الكود (مُصلح)."),
    ("should return None, not 'bool'", "خطأ تهيئة مؤقت في main.py أثناء تعديل سابق (مُصلح)."),
    ("Permission denied", "تعارض حفظ متزامن على ملف مؤقت (تم عزله بالـ PID والـ Thread)."),
    ("BELI_SLOT_CHECKSUM_MISMATCH", "فرق بين قيمة Beli المقروءة من اللعبة ومجموع الخانات المكتشفة بصرياً."),
    ("ACTIVE_QUEUE_BLOCKED_REARM", "المنافس ليس لديه مساحة للفاكهة المنسوخة — النظام بدّل Ctrl+V تلقائياً."),
]


def explain_error_message(err_type: str, msg: str) -> str:
    """Return a concise, human-friendly explanation for a logged exception or audit warning."""
    combined = f"{err_type} {msg}"
    for needle, explanation in _KNOWN_ERROR_EXPLANATIONS:
        if needle.lower() in combined.lower():
            return explanation
    if err_type:
        return f"حدث استثناء ({err_type}) — راجع آخر سطر في التفاصيل."
    return "ملاحظة تشغيلية."


def summarize_error_logs(base_dir: Path, max_trace_lines: int = 35) -> dict[str, Any]:
    """Read tail of trace.log, logs/errors.jsonl, and logs/logic_audit.jsonl safely."""
    bdir = Path(base_dir)
    trace_lines: list[str] = []
    trace_p = bdir / "trace.log"
    if trace_p.exists():
        try:
            all_t = trace_p.read_text(encoding="utf-8", errors="ignore").splitlines()
            trace_lines = all_t[-max_trace_lines:]
        except OSError:
            pass

    err_groups: Counter[tuple[str, str]] = Counter()
    last_ts_by_key: dict[tuple[str, str], str] = {}
    err_p = bdir / "logs" / "errors.jsonl"
    if err_p.exists():
        try:
            lines = err_p.read_text(encoding="utf-8", errors="ignore").splitlines()[-150:]
            for line in lines:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                etype = str(rec.get("type") or "Error")
                tb_lines = (str(rec.get("traceback") or rec.get("msg") or "")).splitlines()
                tail = (tb_lines[-1] if tb_lines else "").strip()[:110]
                key = (etype, tail)
                err_groups[key] += 1
                last_ts_by_key[key] = str(rec.get("ts") or "")
        except OSError:
            pass

    formatted_errors: list[dict[str, Any]] = []
    for (etype, tail), count in err_groups.most_common(8):
        formatted_errors.append(
            {
                "count": count,
                "type": etype,
                "detail": tail,
                "last_ts": last_ts_by_key.get((etype, tail), ""),
                "reason": explain_error_message(etype, tail),
            }
        )

    audit_notes: list[str] = []
    audit_p = bdir / "logs" / "logic_audit.jsonl"
    if audit_p.exists():
        try:
            lines = audit_p.read_text(encoding="utf-8", errors="ignore").splitlines()[-10:]
            for line in lines:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    kind = str(rec.get("kind") or rec.get("event") or "AUDIT")
                    detail = str(rec.get("detail") or rec.get("msg") or "")[:95]
                    ts = str(rec.get("ts") or "")
                    audit_notes.append(f"[{ts}] {kind}: {detail}")
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass

    return {
        "trace_lines": trace_lines,
        "errors": formatted_errors,
        "audit_notes": audit_notes,
    }


def _resolve_fruit_slugs(text: str, catalog_items: list | None = None) -> list[str]:
    low = text.lower()
    found: list[str] = []
    for ar, en in ARABIC_FRUIT_ALIASES.items():
        if ar in text and en not in {"perm"}:
            slug = en.replace(" ", "-")
            if slug not in found:
                found.append(slug)
    if catalog_items:
        norm_txt = normalize_name(text)
        for it in catalog_items:
            nm = normalize_name(it.name)
            if nm and len(nm) >= 3 and re.search(rf"\b{re.escape(nm)}\b", norm_txt):
                if it.slug not in found:
                    found.append(it.slug)
    return found


def parse_natural_instruction(text: str, catalog_items: list | None = None) -> dict[str, Any]:
    """
    Parse natural Arabic or English user instructions into structured app updates & actions.
    Returns {
        "config_updates": dict,
        "account_overrides": dict,
        "targets_update": dict,  # optional buy_targets / sell_targets / upgrade_goal_slug
        "actions": list[str],    # e.g. ["refresh_prices", "toggle_visible"]
        "summary": str,
        "understood": bool,
    }
    """
    raw = (text or "").strip()
    low = raw.lower()
    cfg_updates: dict[str, Any] = {}
    acc_overrides: dict[str, Any] = {}
    targets: dict[str, Any] = {}
    actions: list[str] = []
    notes: list[str] = []

    if not raw:
        return {
            "config_updates": {},
            "account_overrides": {},
            "targets_update": {},
            "actions": [],
            "summary": "اكتب تعليماتك أولاً (مثال: خلّي الاستراتيجية مضمونة الفوز، أو سعر الدولار 56، أو حدّث الأسعار).",
            "understood": False,
        }

    # 1) Trade Strategy
    strat_map = [
        (("مضمون", "مضمونة", "اضمن", "guaranteed", "safe win"), "guaranteed_win", "🛡️ Guaranteed WIN"),
        (("تجميع", "اشتر", "شراء", "تشتري", "accumulate", "buy mode"), "buy_accumulate", "🧲 Buy & Accumulate"),
        (("تصريف", "تصفية", "بيع", "liquidate", "sell mode", "dump"), "sell_liquidate", "📦 Sell & Liquidate"),
        (("ترقية", "سلم", "تطوير", "upgrade", "ladder"), "upgrade_ladder", "🪜 Upgrade Ladder"),
        (("متوازن", "عادي", "طبيعي", "balanced", "normal"), "balanced", "⚖️ Balanced"),
    ]
    for kws, key, label in strat_map:
        if any(k in low or k in raw for k in kws):
            cfg_updates["trade_strategy"] = key
            acc_overrides["trade_strategy"] = key
            notes.append(f"الاستراتيجية ← {label}")
            break

    # 2) Cash Benchmarks (USDT & Kitsune EGP)
    m_usdt = re.search(r"(?:usdt|usd|دولار|الدولار|يوسدت)\D{0,15}(\d+(?:\.\d+)?)", low)
    if m_usdt:
        val = max(1.0, min(10_000.0, float(m_usdt.group(1))))
        cfg_updates["usdt_to_egp"] = round(val, 2)
        notes.append(f"سعر USDT ← {val:.2f} EGP")

    m_kit = re.search(r"(?:kitsune|كيتسوني)\D{0,15}(\d+(?:\.\d+)?)", low)
    if m_kit:
        val = max(1.0, min(100_000.0, float(m_kit.group(1))))
        cfg_updates["anchor_price_egp"] = round(val, 1)
        notes.append(f"سعر Kitsune ← {val:.1f} EGP")

    # 3) Min WIN % / Demand Filter / Font scale
    m_win = re.search(r"(?:ربح|win|فوز|مكسب)\D{0,15}(\d+(?:\.\d+)?)\s*%", low)
    if m_win:
        pct = max(0.0, min(100.0, float(m_win.group(1))))
        cfg_updates["min_win_pct"] = round(pct, 1)
        acc_overrides["min_win_pct"] = round(pct, 1)
        notes.append(f"أقل نسبة ربح ← {pct:.1f}%")

    m_dem = re.search(r"(?:demand|طلب)\D{0,12}(\d{1,2})", low)
    if m_dem:
        dem = max(0, min(10, int(m_dem.group(1))))
        cfg_updates["min_demand_filter"] = dem
        acc_overrides["min_demand_filter"] = dem
        notes.append(f"فلتر الطلب ← {dem}/10")

    m_font = re.search(r"(?:خط|font|حجم)\D{0,18}(\d{2,3})\s*%?", low)
    if m_font:
        pct = max(75, min(150, int(m_font.group(1))))
        sc = round(pct / 100.0, 2)
        if any(w in low for w in ("menu", "قائمة", "منيو")):
            cfg_updates["menu_font_scale"] = sc
            notes.append(f"خط القائمة ← {pct}%")
        elif any(w in low for w in ("overlay", "شاشة", "لعبة", "أوفرلاي", "اوفرلاي")):
            cfg_updates["overlay_font_scale"] = sc
            notes.append(f"خط الأوفرلاي ← {pct}%")
        else:
            cfg_updates["menu_font_scale"] = sc
            cfg_updates["overlay_font_scale"] = sc
            notes.append(f"حجم الخط ← {pct}%")

    # 4) Feature toggles (Autopilot, Audio, Chat, Quota Guard, Liquidity WIN)
    is_off = any(w in low for w in ("اقفل", "عطل", "أوقف", "اوقف", "off", "disable", "stop", "الغ"))
    is_on = any(w in low for w in ("شغل", "فعّل", "فعل", "افتح", "on", "enable", "start"))
    if any(w in low for w in ("autopilot", "تلقائي", "اوتو")):
        if is_off or is_on:
            val = not is_off if is_off else True
            cfg_updates["ai_autopilot"] = val
            notes.append(f"AI Autopilot ← {'ON' if val else 'OFF'}")
    if any(w in low for w in ("صوت", "audio", "نغمة")):
        if is_off or is_on:
            val = not is_off if is_off else True
            cfg_updates["smart_audio_enabled"] = val
            notes.append(f"الصوت الذكي ← {'ON' if val else 'OFF'}")
    if any(w in low for w in ("شات", "chat")):
        if is_off or is_on:
            val = not is_off if is_off else True
            cfg_updates["chat_enabled"] = val
            notes.append(f"وضع الشات ← {'ON' if val else 'OFF'}")
    if any(w in low for w in ("حصة", "quota", "كوتا")):
        if is_off or is_on:
            val = not is_off if is_off else True
            cfg_updates["smart_quota_guard"] = val
            acc_overrides["smart_quota_guard"] = val
            notes.append(f"حماية الحصة ← {'ON' if val else 'OFF'}")

    # 5) Soft Buy/Sell/Upgrade fruit targets
    slugs = _resolve_fruit_slugs(raw, catalog_items)
    if slugs:
        if any(w in low for w in ("هدف ترقية", "اوصل ل", "upgrade to", "goal")):
            targets["upgrade_goal_slug"] = slugs[0]
            notes.append(f"هدف الترقية ← {slugs[0]}")
        elif any(w in low for w in ("ابيع", "بيع", "تبيع", "اصرف", "sell")):
            targets["sell_targets"] = slugs
            notes.append(f"أهداف البيع ← {', '.join(slugs)}")
        elif any(w in low for w in ("اشتري", "أشتري", "اجمع", "أجمع", "عايز", "buy", "want")):
            targets["buy_targets"] = slugs
            notes.append(f"أهداف الشراء ← {', '.join(slugs)}")

    # 6) Immediate UI Actions
    if any(w in low for w in ("حدث الأسعار", "حدّث الأسعار", "حدث الاسعار", "refresh prices", "sync prices")):
        actions.append("refresh_prices")
        notes.append("تحديث الأسعار من الموقع الآن")
    if any(w in low for w in ("دائم", "بيرم", "perm")):
        cfg_updates["default_price_mode"] = "perm"
        notes.append("وضع التقييم ← Permanent")
    elif any(w in low for w in ("فيزيائي", "عادي", "physical")):
        cfg_updates["default_price_mode"] = "physical"
        notes.append("وضع التقييم ← Physical")
    if any(w in low for w in ("اخفي الأوفرلاي", "اخفي الاوفرلاي", "hide overlay")):
        actions.append("toggle_visible")
        notes.append("تبديل إظهار/إخفاء الأوفرلاي")

    understood = bool(notes)
    summary = "✓ تم الفهم والتطبيق: " + " • ".join(notes) if understood else (
        "لم أتعرف على أمر محدد — جرّب مثلاً: «خلّي الاستراتيجية مضمونة الفوز»، «سعر الدولار 56»، «عايز أشتري كيتسوني»، أو «حدّث الأسعار»."
    )
    return {
        "config_updates": cfg_updates,
        "account_overrides": acc_overrides,
        "targets_update": targets,
        "actions": actions,
        "summary": summary,
        "understood": understood,
    }
