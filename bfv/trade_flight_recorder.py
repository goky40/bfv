from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .models import DetectedFruit, format_value

_log = logging.getLogger(__name__)


@dataclass
class _FlightSession:
    session_id: str
    account: str
    started_wall: float
    started_mono: float
    mode: str = "physical"
    events: list[dict] = field(default_factory=list)
    saved_tags: set[str] = field(default_factory=set)
    saved_frames: list[str] = field(default_factory=list)

    last_your_sig: tuple = ()
    last_their_sig: tuple = ()
    last_your_ready: bool = False
    last_their_ready: bool = False
    last_ready_offer_uncertain: bool = False
    last_pitch_landed_mono: float = 0.0
    last_your_items: list[dict] = field(default_factory=list)
    last_their_items: list[dict] = field(default_factory=list)

    their_change_count: int = 0
    your_change_count: int = 0
    their_unready_count: int = 0
    their_first_ready_reaction_sec: float | None = None
    no_space_fruits: list[str] = field(default_factory=list)
    receiver_cap: int | None = None

    peak_your_offer: list[dict] = field(default_factory=list)
    peak_their_offer: list[dict] = field(default_factory=list)
    peak_your_bfv: int = 0
    peak_their_bfv: int = 0


class TradeFlightRecorder:
    """
    Zero-Lag Background Trade & Human-Behavior Flight Recorder (`cache/trade_dataset/`).

    Captures every real trade session for AI training & future R&D inspection:
      1) `episodes.jsonl`: Second-by-second timeline of offers, counter-offers, hesitation
         (Ready -> Unready), opponent reaction speed (`sec`), No-Space errors, and outcome!
      2) `frames/*.jpg`: Asynchronous keyframe JPEGs (~75 KB each, quality=82) at turning points
         ONLY (`peak_offer`, `no_space`, `their_ready`, `outcome`) — 0.0ms impact on game FPS!
      3) `summary_report.json`: Live aggregated Server Meta & Human Behavior analytics report
         ready for both `TradeBehaviorAI` and developer/agent analysis at any time!
      4) Strict Ring-Buffer Cap: keeps max `max_frames` JPEGs (~9 MB) & `max_episodes` JSONL lines.
    """

    def __init__(
        self,
        base_dir: Path | str,
        enabled: bool = True,
        max_frames: int = 120,
        max_episodes: int = 500,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.dataset_dir = self.base_dir / "cache" / "trade_dataset"
        self.frames_dir = self.dataset_dir / "frames"
        self.episodes_path = self.dataset_dir / "episodes.jsonl"
        self.report_path = self.dataset_dir / "summary_report.json"
        self.latest_diagnostics_path = self.dataset_dir / "latest_diagnostics.md"

        self.dataset_dir.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)

        self.enabled = bool(enabled)
        self.max_frames = max(20, int(max_frames))
        self.max_episodes = max(50, int(max_episodes))

        self._lock = threading.RLock()
        self._cur: _FlightSession | None = None
        self._report_cache_mtime: float = -1.0
        self._report_cache_data: dict = {}
        self._io_queue: queue.Queue = queue.Queue(maxsize=48)
        self._stop_ev = threading.Event()
        self._worker = threading.Thread(
            target=self._io_loop, daemon=True, name="TradeFlightRecorderIO"
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop_ev.set()

    # ------------------------------------------------------------------
    # Background Disk Writer (0.0ms on main vision loop!)
    # ------------------------------------------------------------------

    def _io_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                task = self._io_queue.get(timeout=0.8)
            except queue.Empty:
                continue
            try:
                kind = task[0]
                if kind == "save_jpg":
                    _, out_path, frame_bgr = task
                    h, w = frame_bgr.shape[:2]
                    if w > 1280:
                        sc = 1280.0 / float(w)
                        frame_bgr = cv2.resize(
                            frame_bgr,
                            (1280, max(1, int(round(h * sc)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    cv2.imwrite(
                        str(out_path),
                        frame_bgr,
                        [int(cv2.IMWRITE_JPEG_QUALITY), 82],
                    )
                    self._prune_old_frames()
                elif kind == "save_episode":
                    _, record = task
                    self._append_episode_and_rebuild_report(record)
            except Exception as exc:
                _log.debug("Flight recorder worker error: %s", exc)

    def _prune_old_frames(self) -> None:
        try:
            jpgs = sorted(
                self.frames_dir.glob("*.jpg"),
                key=lambda p: p.stat().st_mtime,
            )
            excess = len(jpgs) - self.max_frames
            for old_p in jpgs[: max(0, excess)]:
                try:
                    old_p.unlink()
                except OSError:
                    pass
        except OSError as exc:
            _log.debug("Frame pruning failed: %s", exc)

    def _append_episode_and_rebuild_report(self, record: dict) -> None:
        lines: list[str] = []
        if self.episodes_path.exists():
            try:
                lines = [
                    ln
                    for ln in self.episodes_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if ln.strip()
                ]
            except OSError:
                lines = []
        lines.append(json.dumps(record, ensure_ascii=False))
        lines = lines[-self.max_episodes :]
        tmp = self.episodes_path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(self.episodes_path)
        self._write_latest_diagnostics(record)

        # Rebuild concise AI & Developer Summary Report (`summary_report.json`)
        parsed: list[dict] = []
        for ln in lines:
            try:
                parsed.append(json.loads(ln))
            except (json.JSONDecodeError, ValueError):
                continue

        outcomes = Counter(str(ep.get("outcome", "unknown")) for ep in parsed)
        server_their_seen: Counter = Counter()
        accepted_your_fruits: Counter = Counter()
        no_space_counts: Counter = Counter()
        ready_times: list[float] = []

        for ep in parsed:
            for it in ep.get("peak_their_offer", []):
                server_their_seen[str(it.get("slug", ""))] += int(it.get("qty", 1))
            for ns in ep.get("no_space_fruits", []):
                no_space_counts[str(ns)] += 1
            rt = ep.get("their_first_ready_reaction_sec")
            if isinstance(rt, (int, float)) and rt > 0:
                ready_times.append(float(rt))
            if ep.get("outcome") in {"completed", "their_ready_only"}:
                for it in ep.get("peak_your_offer", []):
                    accepted_your_fruits[str(it.get("slug", ""))] += int(it.get("qty", 1))

        report = {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_recorded_trades": len(parsed),
            "outcomes": dict(outcomes),
            "avg_opponent_ready_reaction_sec": (
                round(sum(ready_times) / len(ready_times), 2) if ready_times else None
            ),
            "most_offered_by_opponents_in_servers": server_their_seen.most_common(12),
            "most_accepted_fruits_from_you": accepted_your_fruits.most_common(12),
            "most_saturated_no_space_fruits": no_space_counts.most_common(10),
            "saved_keyframes_count": len(list(self.frames_dir.glob("*.jpg"))),
        }
        rtmp = self.report_path.with_suffix(".tmp")
        rtmp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        rtmp.replace(self.report_path)

    @staticmethod
    def render_latest_diagnostics(record: dict) -> str:
        """Render a privacy-reduced handoff for project agents; never include account/frame data."""
        def safe(value: object) -> str:
            return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")

        lines = [
            "# Latest trade diagnostics (local, automatically generated)",
            "",
            f"- Time: {safe(record.get('time', 'unknown'))}",
            f"- Outcome: {safe(record.get('outcome', 'unknown'))}",
            f"- Duration: {safe(record.get('duration_sec', '?'))} seconds",
            f"- Peak your offer: {safe(record.get('peak_your_bfv', 0))} BFV",
            f"- Peak other offer: {safe(record.get('peak_their_bfv', 0))} BFV",
            "",
            "> Privacy: account identifiers, player names, screenshot paths, and images are intentionally excluded.",
            "> Events reflect recognized offer snapshots; a detector miss can resemble a removal.",
            "",
            "## Offer and trade events",
            "",
        ]
        for event in record.get("events", []):
            kind = safe(event.get("ev", "EVENT"))
            at = safe(event.get("t", "?"))
            lines.append(f"### {at}s — {kind}")
            changes = event.get("changes", [])
            if changes:
                lines.append("")
                lines.append("| Action | Fruit | Qty | Before → after | Unit BFV | Confidence | Detector |")
                lines.append("|---|---|---:|---:|---:|---:|---|")
                for change in changes:
                    lines.append(
                        "| {action} | {slug} | {qty} | {before} → {after} | {value} | {confidence} | {method} |".format(
                            action=safe(change.get("action", "?")),
                            slug=safe(change.get("slug", "?")),
                            qty=safe(change.get("qty", "?")),
                            before=safe(change.get("before_qty", "?")),
                            after=safe(change.get("after_qty", "?")),
                            value=safe(change.get("unit_bfv", "?")),
                            confidence=safe(change.get("confidence", "?")),
                            method=safe(change.get("method", "?")),
                        )
                    )
            elif event.get("ev", "").endswith("OFFER_CHANGED"):
                lines.extend(["", "No verified item-level delta was available for this offer change."])
            elif event.get("ev") in {"THEIR_READY_ON", "THEIR_UNREADY_HESITATION", "YOUR_READY_ON", "YOUR_READY_OFF"}:
                reaction = event.get("reaction_sec")
                lines.extend(["", f"Ready reaction: {safe(reaction)}s" if reaction is not None else "Ready state changed."])
            elif event.get("ev") == "OPPONENT_NO_SPACE":
                lines.extend(["", f"Capacity warning: {safe(event.get('fruit', '?'))}; cap={safe(event.get('cap', '?'))}."])
            elif event.get("ev") in {"READY_OFFER_UNCERTAIN", "READY_OFFER_CLEAR"}:
                lines.extend([
                    "",
                    f"Offer read: {safe(event.get('recognized_cards', '?'))} recognized; "
                    f"{safe(event.get('last_known_cards', '?'))} last-known; "
                    f"stable frames={safe(event.get('stable_frames', '?'))}.",
                ])
            lines.append("")
        if not record.get("events"):
            lines.append("No events were recorded for the latest finalized trade.")
        return "\n".join(lines).rstrip() + "\n"

    def _write_latest_diagnostics(self, record: dict) -> None:
        try:
            tmp = self.latest_diagnostics_path.with_suffix(".tmp")
            tmp.write_text(self.render_latest_diagnostics(record), encoding="utf-8")
            tmp.replace(self.latest_diagnostics_path)
        except OSError as exc:
            _log.debug("Failed writing latest diagnostics: %s", exc)

    def _enqueue_keyframe(self, sess: _FlightSession, tag: str, frame_bgr: np.ndarray | None) -> None:
        if not self.enabled or frame_bgr is None or tag in sess.saved_tags:
            return
        sess.saved_tags.add(tag)
        fname = f"{sess.session_id}_{tag}.jpg"
        sess.saved_frames.append(fname)
        try:
            self._io_queue.put_nowait(("save_jpg", self.frames_dir / fname, frame_bgr.copy()))
        except queue.Full:
            pass

    # ------------------------------------------------------------------
    # Live Hooks Called from `main.py`
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_offer(offer: list[DetectedFruit], mode: str) -> list[dict]:
        by_slug: dict[str, dict] = {}
        for d in offer:
            if d.method not in {"hybrid", "ocr", "picker-verified"} and d.confidence < 0.80:
                continue
            s = d.item.slug
            q = max(1, int(d.quantity))
            if s not in by_slug:
                by_slug[s] = {
                    "slug": s,
                    "name": d.item.name,
                    "qty": q,
                    "unit_bfv": d.unit_value(mode),
                    "confidence": round(float(d.confidence), 3),
                    "method": str(d.method),
                }
            else:
                by_slug[s]["qty"] += q
                # Preserve the strongest evidence seen for a merged fruit stack.
                by_slug[s]["confidence"] = max(
                    by_slug[s]["confidence"], round(float(d.confidence), 3)
                )
                if d.method in {"hybrid", "ocr", "picker-verified"}:
                    by_slug[s]["method"] = str(d.method)
        return sorted(by_slug.values(), key=lambda x: (-x["unit_bfv"], x["slug"]))

    @staticmethod
    def _offer_delta(before: tuple, after: tuple, before_items: list[dict], after_items: list[dict]) -> list[dict]:
        """Describe per-fruit quantity additions/removals/replacements between snapshots."""
        old_qty = dict(before)
        new_qty = dict(after)
        old_meta = {x["slug"]: x for x in before_items}
        new_meta = {x["slug"]: x for x in after_items}
        changes: list[dict] = []
        for slug in sorted(set(old_qty) | set(new_qty)):
            delta = new_qty.get(slug, 0) - old_qty.get(slug, 0)
            if not delta:
                continue
            item = new_meta.get(slug) or old_meta.get(slug, {})
            changes.append({
                "action": "ADD" if delta > 0 else "REMOVE",
                "slug": slug,
                "qty": abs(delta),
                "before_qty": old_qty.get(slug, 0),
                "after_qty": new_qty.get(slug, 0),
                "unit_bfv": item.get("unit_bfv", 0),
                "confidence": item.get("confidence"),
                "method": item.get("method"),
            })
        return changes

    def observe_in_trade(
        self,
        frame_bgr: np.ndarray | None,
        account_label: str,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str,
        your_ready: bool,
        their_ready: bool,
        newly_blocked_slug: str = "",
        receiver_cap: int | None = None,
        their_offer_uncertain: bool = False,
        recognized_their_cards: int | None = None,
        last_known_their_cards: int | None = None,
        ready_offer_stable_frames: int = 0,
    ) -> None:
        if not self.enabled:
            return
        now_m = time.monotonic()
        with self._lock:
            if self._cur is None:
                sid = datetime.now().strftime("tr_%Y%m%d_%H%M%S")
                self._cur = _FlightSession(
                    session_id=sid,
                    account=account_label or "default",
                    started_wall=time.time(),
                    started_mono=now_m,
                    mode=mode,
                )
                self._cur.events.append({"t": 0.0, "ev": "TRADE_OPENED"})

            sess = self._cur
            rel_t = round(now_m - sess.started_mono, 2)

            if bool(their_offer_uncertain) != sess.last_ready_offer_uncertain:
                sess.last_ready_offer_uncertain = bool(their_offer_uncertain)
                sess.events.append(
                    {
                        "t": rel_t,
                        "ev": "READY_OFFER_UNCERTAIN" if their_offer_uncertain else "READY_OFFER_CLEAR",
                        "recognized_cards": recognized_their_cards,
                        "last_known_cards": last_known_their_cards,
                        "stable_frames": int(ready_offer_stable_frames),
                    }
                )

            y_ser = self._serialize_offer(your_offer, mode)
            t_ser = self._serialize_offer(their_offer, mode)
            y_sig = tuple((x["slug"], x["qty"]) for x in y_ser)
            t_sig = tuple((x["slug"], x["qty"]) for x in t_ser)
            y_bfv = sum(x["unit_bfv"] * x["qty"] for x in y_ser)
            t_bfv = sum(x["unit_bfv"] * x["qty"] for x in t_ser)

            if t_sig != sess.last_their_sig:
                before_sig = sess.last_their_sig
                before_items = sess.last_their_items
                sess.last_their_sig = t_sig
                sess.last_their_items = t_ser
                sess.their_change_count += 1
                sess.last_pitch_landed_mono = now_m
                sess.events.append(
                    {
                        "t": rel_t,
                        "ev": "THEIR_OFFER_CHANGED",
                        "changes": self._offer_delta(before_sig, t_sig, before_items, t_ser),
                        "before": before_items,
                        "after": t_ser,
                        "bfv": t_bfv,
                    }
                )

            if y_sig != sess.last_your_sig:
                before_sig = sess.last_your_sig
                before_items = sess.last_your_items
                sess.last_your_sig = y_sig
                sess.last_your_items = y_ser
                sess.your_change_count += 1
                sess.last_pitch_landed_mono = now_m
                sess.events.append(
                    {
                        "t": rel_t,
                        "ev": "YOUR_OFFER_CHANGED",
                        "changes": self._offer_delta(before_sig, y_sig, before_items, y_ser),
                        "before": before_items,
                        "after": y_ser,
                        "bfv": y_bfv,
                    }
                )

            if (y_bfv + t_bfv) >= (sess.peak_your_bfv + sess.peak_their_bfv) and (y_bfv > 0 or t_bfv > 0):
                sess.peak_your_offer = y_ser
                sess.peak_their_offer = t_ser
                sess.peak_your_bfv = y_bfv
                sess.peak_their_bfv = t_bfv
                if y_bfv > 0 and t_bfv > 0:
                    self._enqueue_keyframe(sess, "both_offers", frame_bgr)

            if newly_blocked_slug:
                if newly_blocked_slug not in sess.no_space_fruits:
                    sess.no_space_fruits.append(newly_blocked_slug)
                sess.events.append(
                    {"t": rel_t, "ev": "OPPONENT_NO_SPACE", "fruit": newly_blocked_slug, "cap": receiver_cap}
                )
                self._enqueue_keyframe(sess, f"nospace_{newly_blocked_slug[:12]}", frame_bgr)

            if receiver_cap is not None:
                sess.receiver_cap = receiver_cap

            if their_ready != sess.last_their_ready:
                sess.last_their_ready = their_ready
                if their_ready:
                    react_s = (
                        round(now_m - sess.last_pitch_landed_mono, 2)
                        if sess.last_pitch_landed_mono > 0
                        else rel_t
                    )
                    if sess.their_first_ready_reaction_sec is None:
                        sess.their_first_ready_reaction_sec = react_s
                    sess.events.append({"t": rel_t, "ev": "THEIR_READY_ON", "reaction_sec": react_s})
                    self._enqueue_keyframe(sess, "their_ready", frame_bgr)
                else:
                    sess.their_unready_count += 1
                    sess.events.append({"t": rel_t, "ev": "THEIR_UNREADY_HESITATION"})

            if your_ready != sess.last_your_ready:
                sess.last_your_ready = your_ready
                sess.events.append({"t": rel_t, "ev": "YOUR_READY_ON" if your_ready else "YOUR_READY_OFF"})

    def finalize_session(
        self,
        outcome: str = "",
        outcome_frame_bgr: np.ndarray | None = None,
    ) -> dict | None:
        """Finalize and persist the current trade episode (if meaningful activity happened)."""
        with self._lock:
            sess = self._cur
            if sess is None:
                return None
            self._cur = None

        has_real_data = bool(
            sess.peak_your_bfv > 0 or sess.peak_their_bfv > 0 or sess.no_space_fruits
        )
        if not has_real_data:
            return None

        dur = round(time.monotonic() - sess.started_mono, 2)
        if outcome:
            self._enqueue_keyframe(sess, f"outcome_{outcome}", outcome_frame_bgr)

        eff_outcome = outcome or (
            "their_ready_only"
            if sess.their_first_ready_reaction_sec is not None
            else "closed_or_jumped"
        )
        net_bfv = sess.peak_their_bfv - sess.peak_your_bfv

        record = {
            "session_id": sess.session_id,
            "time": datetime.fromtimestamp(sess.started_wall).strftime("%Y-%m-%d %H:%M:%S"),
            "account": sess.account,
            "duration_sec": dur,
            "outcome": eff_outcome,
            "peak_your_bfv": sess.peak_your_bfv,
            "peak_their_bfv": sess.peak_their_bfv,
            "net_bfv_diff": net_bfv,
            "net_bfv_str": (
                f"+{format_value(net_bfv)}" if net_bfv >= 0 else f"-{format_value(abs(net_bfv))}"
            ),
            "peak_your_offer": sess.peak_your_offer,
            "peak_their_offer": sess.peak_their_offer,
            "their_change_count": sess.their_change_count,
            "your_change_count": sess.your_change_count,
            "their_unready_hesitations": sess.their_unready_count,
            "their_first_ready_reaction_sec": sess.their_first_ready_reaction_sec,
            "no_space_fruits": sess.no_space_fruits,
            "receiver_cap": sess.receiver_cap,
            "keyframes": sess.saved_frames,
            "events": sess.events[-200:],
        }
        if self.enabled:
            try:
                self._io_queue.put_nowait(("save_episode", record))
            except queue.Full:
                pass
        return record

    def get_server_meta_radar(self) -> tuple[set[str], set[str], str]:
        """
        Live Server Meta Radar (reads `summary_report.json` with 0ms mtime cache):
          Returns `(oversupplied_dumping_slugs, hot_accepted_slugs, radar_headline_text)`!
        """
        if not self.report_path.exists():
            return set(), set(), "📡 Server Meta Radar: Collecting live trades (0 recorded yet)"
        try:
            mt = self.report_path.stat().st_mtime
            with self._lock:
                if mt != self._report_cache_mtime:
                    self._report_cache_data = json.loads(
                        self.report_path.read_text(encoding="utf-8")
                    )
                    self._report_cache_mtime = mt
                rep = dict(self._report_cache_data)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            return set(), set(), "📡 Server Meta Radar: Ready"

        tot = int(rep.get("total_recorded_trades", 0))
        if tot <= 0:
            return set(), set(), "📡 Server Meta Radar: Collecting live trades..."

        offered = rep.get("most_offered_by_opponents_in_servers", []) or []
        accepted = rep.get("most_accepted_fruits_from_you", []) or []
        acc_map = {str(k): int(v) for k, v in accepted if k}

        dumping: set[str] = set()
        hot: set[str] = set()
        if tot >= 4:
            for slug, cnt in offered:
                if slug and int(cnt) >= max(3, int(tot * 0.38)) and acc_map.get(str(slug), 0) == 0:
                    dumping.add(str(slug))
            for slug, cnt in accepted[:4]:
                if slug and int(cnt) >= 2:
                    hot.add(str(slug))

        top_sup = ", ".join(f"{s}({c})" for s, c in offered[:3]) if offered else "none"
        top_dem = ", ".join(f"{s}({c})" for s, c in accepted[:3]) if accepted else "learning"
        summary = f"📡 Meta ({tot} trades) • Most Offered: {top_sup} • Most Accepted: {top_dem}"
        return dumping, hot, summary

    def dataset_stats_summary(self) -> str:
        n_eps = 0
        if self.episodes_path.exists():
            try:
                n_eps = sum(
                    1
                    for ln in self.episodes_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if ln.strip()
                )
            except OSError:
                n_eps = 0
        n_jpg = len(list(self.frames_dir.glob("*.jpg")))
        state_s = "ON" if self.enabled else "OFF"
        return f"FlightRecorder={state_s} ({n_eps} episodes, {n_jpg}/{self.max_frames} keyframes)"
