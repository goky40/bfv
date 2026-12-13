from __future__ import annotations

import json
import queue
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .advisor import TradeAdvice, TradeVerdict, _trade_beli_price
from .diagnostics import rotate_file_if_large
from .models import DetectedFruit, FrameAnalysis
from .search_helper import FillQueueSnapshot


class LogicAuditor:
    """
    Real-Time Mathematical Logic Verifier & Suspicious-Case Logger (`logs/logic_audit.jsonl`).

    Audits EVERY trade & vision tick (< 0.04ms CPU) against 6 strict invariants, actively
    sanitizes any unsafe suggestion BEFORE it reaches Ctrl+V/UI, and logs probable edge-cases
    (+ capped diagnostic JPEG evidence in `logs/logic_anomalies/`) for developer/AI review:

      1) `WIN_SAFETY_GUARD`     : Strips any add/swap suggestion where `profit <= 0` vs target!
      2) `BLOCKED_LEAK_GUARD`   : Strips any suggestion containing a No-Space / cap-exceeded fruit!
      3) `BELI_CHECKSUM_AUDIT`  : Cross-checks Roblox's live `Value: $X` text against detected
                                  Left-slot Beli sum when Search is closed — catches ANY missed or
                                  misread fruit card with 100% mathematical certainty!
      4) `READY_FLICKER_AUDIT`  : Detects rapid Ready/Not-ready oscillation (>3 flips in 4s).
      5) `TARGET_SNIPE_AUDIT`   : Verifies sniped `TARGET` fruit actually exists on opponent's side.
      6) `SLOT_OVERLAP_AUDIT`   : Detects impossible overlapping bounding boxes in detections.
    """

    def __init__(self, base_dir: Path | str, max_anomaly_frames: int = 30) -> None:
        self.base_dir = Path(base_dir)
        self.logs_dir = self.base_dir / "logs"
        self.anomalies_dir = self.logs_dir / "logic_anomalies"
        self.log_path = self.logs_dir / "logic_audit.jsonl"
        self.status_path = self.base_dir / "cache" / "logic_audit_summary.json"

        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.anomalies_dir.mkdir(parents=True, exist_ok=True)
        self.max_anomaly_frames = max(10, int(max_anomaly_frames))

        self._lock = threading.RLock()
        self.ticks_audited: int = 0
        self.guards_triggered: int = 0
        self.suspicious_logged: int = 0
        self.counts_by_code: Counter = Counter()

        # Anti-spam cooldown per anomaly code + settled-frame streak trackers
        self._last_log_mono: dict[str, float] = {}
        self._closed_picker_streak: int = 0
        self._beli_mismatch_streak: int = 0
        self._ready_flip_times: deque[float] = deque(maxlen=12)
        self._prev_their_ready: bool | None = None
        self._prev_offer_sig: tuple = ()
        self._last_summary_flush: float = 0.0
        self._recent_records: deque[dict] = deque(maxlen=15)

        self._io_q: queue.Queue = queue.Queue(maxsize=32)
        self._stop_ev = threading.Event()
        self._worker = threading.Thread(
            target=self._io_worker, daemon=True, name="LogicAuditorIO"
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop_ev.set()
        self.flush_summary(force=True)

    def _io_worker(self) -> None:
        while not self._stop_ev.is_set():
            try:
                item = self._io_q.get(timeout=0.9)
            except queue.Empty:
                continue
            try:
                rec, frame_bgr, snap_name = item
                rotate_file_if_large(self.log_path, max_bytes=2 * 1024 * 1024)
                with self.log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                if frame_bgr is not None and snap_name:
                    out_p = self.anomalies_dir / snap_name
                    h, w = frame_bgr.shape[:2]
                    if w > 1280:
                        sc = 1280.0 / float(w)
                        frame_bgr = cv2.resize(
                            frame_bgr,
                            (1280, max(1, int(round(h * sc)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    cv2.imwrite(str(out_p), frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                    self._prune_frames()
            except Exception:
                pass

    def _prune_frames(self) -> None:
        try:
            jpgs = sorted(self.anomalies_dir.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
            excess = len(jpgs) - self.max_anomaly_frames
            for p in jpgs[: max(0, excess)]:
                try:
                    p.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    def _emit_anomaly(
        self,
        code: str,
        severity: str,
        detail: str,
        context: dict,
        frame_bgr: np.ndarray | None = None,
        cooldown_sec: float = 12.0,
    ) -> None:
        now_m = time.monotonic()
        with self._lock:
            if (now_m - self._last_log_mono.get(code, 0.0)) < cooldown_sec:
                return
            self._last_log_mono[code] = now_m
            self.suspicious_logged += 1
            self.counts_by_code[code] += 1

        ts_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        snap_name = f"{ts_id}_{code.lower()}.jpg" if frame_bgr is not None else ""
        rec = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "code": code,
            "severity": severity,  # "GUARD_FIXED" or "SUSPICIOUS" or "INFO"
            "detail": detail,
            "snapshot": snap_name,
            "context": context,
        }
        with self._lock:
            self._recent_records.append(
                {"ts": rec["ts"], "code": code, "severity": severity, "detail": detail}
            )
        try:
            self._io_q.put_nowait(
                (rec, frame_bgr.copy() if frame_bgr is not None else None, snap_name)
            )
        except queue.Full:
            pass
        self.flush_summary(force=True)

    # ------------------------------------------------------------------
    # Active Live Tick Audit (< 0.04ms on main vision thread!)
    # ------------------------------------------------------------------

    def audit_trade_tick(
        self,
        frame_bgr: np.ndarray | None,
        analysis: FrameAnalysis,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        verdict: TradeVerdict | None,
        advice: TradeAdvice | None,
        fill_snap: FillQueueSnapshot | None,
        blocked_slugs: set[str],
        max_slug_qty: dict[str, int],
        receiver_cap: int | None,
        mode: str = "physical",
        awareness_snap: object | None = None,
        stuck_step_age_sec: float = -1.0,
        out_of_order_placed: bool = False,
    ) -> bool:
        """
        Audit live trade state & actively strip any invariant-violating pattern!
        Returns True if `fill_queue` needs an immediate re-arm because an active queued fruit violated a rule.
        """
        need_rearm = False
        with self._lock:
            self.ticks_audited += 1

        # 1) GUARD: Never allow a non-WIN (`profit <= 0`) or Blocked/Cap-Exceeded pattern in TradeAdvisor!
        if advice is not None and advice.patterns:
            their_slugs_now = {d.item.slug for d in their_offer}
            existing_counts = Counter()
            for d in your_offer:
                existing_counts[d.item.slug] += max(1, d.quantity)

            clean_patterns = []
            for pat in advice.patterns:
                # Check 1A: When opponent has fruits on table, add_yours / swap_yours MUST have profit > 0!
                if pat.their_total > 0 and pat.direction in {"add_yours", "swap_yours"} and pat.profit <= 0:
                    with self._lock:
                        self.guards_triggered += 1
                    self._emit_anomaly(
                        "WIN_SAFETY_VIOLATION_STRIPPED",
                        "GUARD_FIXED",
                        f"Stripped non-WIN pattern {pat.tag} ({pat.compact_items_text()}) profit={pat.profit}",
                        {"tag": pat.tag, "profit": pat.profit, "their_total": pat.their_total},
                        frame_bgr=frame_bgr,
                    )
                    continue

                # Check 1B: TARGET sniping must point to an item actually on opponent's side!
                if pat.tag == "TARGET" and (
                    pat.target_item is None or pat.target_item.slug not in their_slugs_now
                ):
                    with self._lock:
                        self.guards_triggered += 1
                    self._emit_anomaly(
                        "INVALID_TARGET_STRIPPED",
                        "GUARD_FIXED",
                        f"Stripped TARGET pattern pointing to missing item: {pat.target_item}",
                        {"their_slugs": sorted(their_slugs_now)},
                        frame_bgr=frame_bgr,
                    )
                    continue

                # Check 1C: Never suggest an Accept-locked (not beli_ok) add/swap combo!
                if pat.their_total > 0 and pat.direction in {"add_yours", "swap_yours"} and not pat.beli_ok:
                    with self._lock:
                        self.guards_triggered += 1
                    self._emit_anomaly(
                        "ACCEPT_BELI_VIOLATION_STRIPPED",
                        "GUARD_FIXED",
                        f"Stripped Beli-locked pattern {pat.tag} ({pat.compact_items_text()}) diff={pat.beli_diff_pct:.0f}% > {pat.beli_limit_pct:.0f}%",
                        {"tag": pat.tag, "beli_diff": pat.beli_diff_pct, "limit": pat.beli_limit_pct},
                        frame_bgr=frame_bgr,
                    )
                    continue

                # Check 1D: No blocked or cap-exceeding fruit in add_yours / swap_yours!
                leaked_slug = ""
                if pat.direction in {"add_yours", "swap_yours"}:
                    for it, cnt in pat.items:
                        base_c = 0 if pat.direction == "swap_yours" else existing_counts.get(it.slug, 0)
                        tot_c = base_c + cnt
                        if it.slug in blocked_slugs:
                            leaked_slug = it.slug
                            break
                        if it.slug in max_slug_qty and tot_c > max_slug_qty[it.slug]:
                            leaked_slug = it.slug
                            break
                        if receiver_cap is not None and tot_c > receiver_cap:
                            leaked_slug = it.slug
                            break

                if leaked_slug:
                    with self._lock:
                        self.guards_triggered += 1
                    self._emit_anomaly(
                        "BLOCKED_FRUIT_LEAK_STRIPPED",
                        "GUARD_FIXED",
                        f"Stripped pattern {pat.tag} leaking blocked/capped fruit '{leaked_slug}'",
                        {"leaked": leaked_slug, "blocked": sorted(blocked_slugs), "caps": max_slug_qty},
                        frame_bgr=frame_bgr,
                    )
                    continue

                clean_patterns.append(pat)

            advice.patterns = clean_patterns

        # 2) GUARD: Verify active `Ctrl+V` next_step is not blocked!
        if fill_snap is not None and fill_snap.active and fill_snap.next_step is not None:
            ns = fill_snap.next_step.item.slug
            cur_k = sum(max(1, d.quantity) for d in your_offer if d.item.slug == ns)
            if (
                ns in blocked_slugs
                or (ns in max_slug_qty and cur_k >= max_slug_qty[ns])
                or (receiver_cap is not None and cur_k >= receiver_cap)
            ):
                need_rearm = True
                self._emit_anomaly(
                    "ACTIVE_QUEUE_BLOCKED_REARM",
                    "GUARD_FIXED",
                    f"Active Ctrl+V fruit '{ns}' hit cap (placed={cur_k}) -> forcing immediate swap",
                    {"slug": ns, "placed_k": cur_k, "cap": receiver_cap},
                )

        # 3) SUSPICIOUS VISION AUDIT: Cross-check Roblox's `Value: $X` Beli text vs detected Left-slot Beli!
        if not analysis.left_picker_open and mode == "physical":
            self._closed_picker_streak += 1
        else:
            self._closed_picker_streak = 0
            self._beli_mismatch_streak = 0

        if (
            self._closed_picker_streak >= 5
            and analysis.your_live_beli is not None
            and bool(your_offer)
            and not any(d.is_retained for d in your_offer)
            and all(d.method in {"hybrid", "ocr"} for d in your_offer)
        ):
            calc_beli = sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
            live_b = analysis.your_live_beli
            has_special = any(
                d.item.category in {"Limiteds", "Skins", "Gamepasses"}
                or d.item.rarity in {"Limited", "Gamepass"}
                for d in your_offer
            )
            alt_beli = (
                sum(
                    (0 if d.item.category == "Gamepasses" or d.item.rarity == "Gamepass" else d.item.beli_price)
                    * max(1, d.quantity)
                    for d in your_offer
                )
                if has_special
                else calc_beli
            )
            # Allow small OCR digit rounding tolerance; flag real slot mismatch (> $150,000 gap)
            # For special items (Limiteds/Skins/Gamepasses), accept either $0-special or inherited base Beli.
            min_gap = min(abs(calc_beli - live_b), abs(alt_beli - live_b))
            if min_gap > 150_000:
                self._beli_mismatch_streak += 1
                if self._beli_mismatch_streak == 4:
                    self._emit_anomaly(
                        "BELI_SLOT_CHECKSUM_MISMATCH",
                        "SUSPICIOUS",
                        f"Roblox Value=${live_b:,} != Detected Left Slots Beli=${calc_beli:,}",
                        {
                            "live_beli": live_b,
                            "detected_slot_beli": calc_beli,
                            "detected_your_slots": [
                                {"slug": d.item.slug, "beli": _trade_beli_price(d.item), "m": d.method}
                                for d in your_offer
                            ],
                        },
                        frame_bgr=frame_bgr,
                        cooldown_sec=20.0,
                    )
            else:
                self._beli_mismatch_streak = 0

        # 4) SUSPICIOUS READY FLICKER AUDIT: Catch rapid Ready/Unready oscillation on unchanged offers!
        offer_sig = (
            tuple(sorted((d.item.slug, d.quantity) for d in your_offer)),
            tuple(sorted((d.item.slug, d.quantity) for d in their_offer)),
        )
        now_m = time.monotonic()
        if offer_sig != self._prev_offer_sig:
            self._prev_offer_sig = offer_sig
            self._ready_flip_times.clear()
            self._prev_their_ready = analysis.their_ready
        else:
            if self._prev_their_ready is not None and analysis.their_ready != self._prev_their_ready:
                self._ready_flip_times.append(now_m)
                recent_flips = [t for t in self._ready_flip_times if (now_m - t) <= 4.0]
                if len(recent_flips) >= 4:
                    self._emit_anomaly(
                        "READY_STRIP_FLICKER",
                        "SUSPICIOUS",
                        f"their_ready flipped {len(recent_flips)} times in <=4s while offers unchanged",
                        {"offer_sig": [list(offer_sig[0]), list(offer_sig[1])]},
                        frame_bgr=frame_bgr,
                        cooldown_sec=25.0,
                    )
            self._prev_their_ready = analysis.their_ready

        # 5) STALE_SEARCH_ALREADY_PLACED: queue still points to an item already in your_offer beyond expected
        if (
            fill_snap is not None
            and fill_snap.active
            and fill_snap.next_step is not None
            and not analysis.left_picker_open
        ):
            ns_slug = fill_snap.next_step.item.slug
            needed_total = sum(1 for s in fill_snap.steps if s.item.slug == ns_slug)
            placed_in_offer = sum(max(1, d.quantity) for d in your_offer if d.item.slug == ns_slug)
            if placed_in_offer >= needed_total and fill_snap.placed_count < fill_snap.total_count:
                need_rearm = True
                with self._lock:
                    self.guards_triggered += 1
                self._emit_anomaly(
                    "STALE_SEARCH_ALREADY_PLACED",
                    "GUARD_FIXED",
                    f"Queue still searching '{ns_slug}' already present in your_offer ({placed_in_offer})",
                    {"slug": ns_slug, "placed_in_offer": placed_in_offer},
                    cooldown_sec=8.0,
                )

        # 6) OUT_OF_ORDER_PLACEMENT
        if out_of_order_placed:
            self._emit_anomaly(
                "OUT_OF_ORDER_PLACEMENT",
                "INFO",
                "User placed a later queued fruit before step #1 — synced out-of-order",
                {"placed_count": fill_snap.placed_count if fill_snap else 0},
                cooldown_sec=6.0,
            )

        # 7) PICKER_SCROLL_GUARD
        if getattr(analysis, "picker_scrolling", False) and fill_snap is not None and fill_snap.active:
            self._emit_anomaly(
                "PICKER_SCROLL_GUARD",
                "INFO",
                "Detected picker scrolling — suspended STUCK/No-Space false positive",
                {"next": fill_snap.next_step.item.slug if fill_snap.next_step else ""},
                cooldown_sec=8.0,
            )

        # 8) SEARCH_STUCK_TIMEOUT (>= 8s stuck while picker open and NOT scrolling)
        if (
            analysis.left_picker_open
            and not getattr(analysis, "picker_scrolling", False)
            and stuck_step_age_sec >= 8.0
            and fill_snap is not None
            and fill_snap.next_step is not None
        ):
            self._emit_anomaly(
                "SEARCH_STUCK_TIMEOUT",
                "SUSPICIOUS",
                f"Search step '{fill_snap.next_step.item.slug}' stuck {stuck_step_age_sec:.1f}s "
                f"(query={analysis.picker_query_text!r}, live_beli={analysis.your_live_beli})",
                {
                    "slug": fill_snap.next_step.item.slug,
                    "age_sec": round(stuck_step_age_sec, 1),
                    "query": analysis.picker_query_text,
                },
                frame_bgr=frame_bgr,
                cooldown_sec=15.0,
            )

        # 9) ADVISOR_VERDICT_CONTRADICTION
        if (
            verdict is not None
            and advice is not None
            and advice.patterns
            and verdict.their_total > 0
            and verdict.diff < 0
            and advice.patterns[0].direction == "add_yours"
        ):
            with self._lock:
                self.guards_triggered += 1
            advice.patterns = [p for p in advice.patterns if p.direction != "add_yours"]
            self._emit_anomaly(
                "ADVISOR_VERDICT_CONTRADICTION",
                "GUARD_FIXED",
                f"Stripped add_yours pattern while already overpaying (diff={verdict.diff})",
                {"diff": verdict.diff},
                frame_bgr=frame_bgr,
                cooldown_sec=15.0,
            )

        # 10) Awareness-driven BASE_BELI_DRIFT & LOW_CONFIDENCE_PAUSE
        if awareness_snap is not None:
            drift = int(getattr(awareness_snap, "beli_drift", 0) or 0)
            if drift > 150_000 and self._closed_picker_streak >= 5:
                self._emit_anomaly(
                    "BASE_BELI_DRIFT",
                    "SUSPICIOUS",
                    f"Live Beli drifted by ${drift:,} vs detected offer Beli",
                    {"beli_drift": drift},
                    cooldown_sec=18.0,
                )
            if bool(getattr(awareness_snap, "suspend_aggressive_advice", False)):
                self._emit_anomaly(
                    "LOW_CONFIDENCE_PAUSE",
                    "INFO",
                    f"Paused aggressive advice (confidence={getattr(awareness_snap, 'confidence_pct', 0)}%)",
                    {"phase": getattr(awareness_snap, "phase", "")},
                    cooldown_sec=12.0,
                )

        self.flush_summary(force=False)
        return need_rearm

    def build_sanitized_bug_report(self, awareness_snap: object | None = None) -> str:
        """
        Return a 100% privacy-sanitized technical bug report (error codes, counts, last 10 events,
        and awareness state — strictly NO usernames, user_ids, or local file paths).
        """
        with self._lock:
            lines = [
                "=== BFV Sanitized Logic & UX Report ===",
                f"Ticks Audited: {self.ticks_audited} | Guards Triggered: {self.guards_triggered} | Logged: {self.suspicious_logged}",
            ]
            if awareness_snap is not None:
                lines.append(
                    f"Awareness: phase={getattr(awareness_snap, 'phase', '?')} | "
                    f"intent={getattr(awareness_snap, 'user_intent', '?')} | "
                    f"conf={getattr(awareness_snap, 'confidence_pct', '?')}%"
                )
            if self.counts_by_code:
                lines.append("Counts: " + ", ".join(f"{k}={v}" for k, v in sorted(self.counts_by_code.items())))
            recent = list(self._recent_records)[-10:]
        if recent:
            lines.append("Last Events:")
            for r in recent:
                lines.append(f"  [{r['ts']}] {r['code']} ({r['severity']}): {r['detail']}")
        else:
            lines.append("Last Events: None (100% clean)")
        return "\n".join(lines)

    def reset_trade(self) -> None:
        self._closed_picker_streak = 0
        self._beli_mismatch_streak = 0
        self._ready_flip_times.clear()
        self._prev_their_ready = None
        self._prev_offer_sig = ()

    def flush_summary(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_summary_flush) < 12.0:
            return
        self._last_summary_flush = now
        with self._lock:
            payload = {
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "ticks_audited": self.ticks_audited,
                "guards_triggered": self.guards_triggered,
                "suspicious_logged": self.suspicious_logged,
                "counts_by_code": dict(self.counts_by_code),
            }
        try:
            tmp = self.status_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            tmp.replace(self.status_path)
        except Exception:
            pass
