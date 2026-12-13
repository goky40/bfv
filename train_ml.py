from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from bfv.auto_trainer import harvest_screenshot_file
from bfv.detector import FruitDetector
from bfv.ml_model import (
    BG_SLUG,
    FruitMLClassifier,
    QuantityMLClassifier,
    TradeSlotMLClassifier,
    save_real_qty_crop,
)
from bfv.scraper import PriceCatalog


def harvest_qty_from_existing_crops(
    catalog: PriceCatalog,
    samples_dir: Path,
    qty_samples_dir: Path,
) -> int:
    """Extract verified quantity labels from already-collected real gameplay fruit crops."""
    if not samples_dir.exists():
        return 0
    det = FruitDetector(catalog, enable_ocr=True)
    added = 0
    for cdir in sorted(samples_dir.iterdir()):
        if not cdir.is_dir() or cdir.name == BG_SLUG:
            continue
        for img_f in sorted(cdir.glob("*.png")):
            img = cv2.imread(str(img_f))
            if img is None or img.size == 0:
                continue
            _, _, qty, _ = det.read_card_ocr(img)
            if save_real_qty_crop(img, qty, qty_samples_dir=qty_samples_dir):
                added += 1
    det.stop()
    return added


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train / fine-tune ALL 3 Blox Fruits ML Models (Fruit+BG, Quantity, Trade Slot). Safe to run while run.bat is open — run.bat auto hot-reloads!"
    )
    parser.add_argument(
        "screenshots",
        nargs="*",
        help="Optional Treasure or TREASURE TRADE screenshot files/folders to harvest real crops from.",
    )
    parser.add_argument(
        "--synth-per-class",
        type=int,
        default=40,
        help="Synthetic augmented cards per fruit class (default: 40).",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=60,
        help="Softmax fine-tuning epochs (default: 60).",
    )
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    cache_dir = base_dir / "cache"
    samples_dir = cache_dir / "training_samples"
    qty_samples_dir = cache_dir / "qty_samples"
    trade_samples_dir = cache_dir / "trade_samples"
    fruit_model_path = cache_dir / "fruit_ml_model.npz"
    qty_model_path = cache_dir / "qty_ml_model.npz"
    trade_model_path = cache_dir / "trade_ml_model.npz"
    default_shots_dir = base_dir / "screenshots"
    default_shots_dir.mkdir(exist_ok=True)

    catalog = PriceCatalog(cache_dir=cache_dir)
    if len(catalog.all_items()) == 0:
        print("[ML] Cache empty -> fetching live catalog & icons...")
        catalog.fetch_live_sync(download_icons=True)

    shot_files: list[Path] = []
    for raw in args.screenshots:
        p = Path(raw)
        if p.is_dir():
            for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
                shot_files.extend(sorted(p.glob(ext)))
        elif p.is_file():
            shot_files.append(p)
    for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
        for p in sorted(default_shots_dir.glob(ext)):
            if p not in shot_files:
                shot_files.append(p)

    if shot_files:
        print(f"[ML] Scanning {len(shot_files)} screenshot(s) (Treasure + Trade + Background)...")
        det = FruitDetector(catalog, enable_ocr=True)
        tot_i, tot_t, tot_b = 0, 0, 0
        for sp in shot_files:
            ni, nt, nb = harvest_screenshot_file(
                sp, det, samples_dir, qty_samples_dir, trade_samples_dir
            )
            tot_i += ni
            tot_t += nt
            tot_b += nb
            print(f"  * {sp.name}: +{ni} treasure, +{nt} trade, +{nb} background")
        det.stop()
        print(f"[ML] Harvested total: +{tot_i} treasure, +{tot_t} trade, +{tot_b} background")

    if not qty_samples_dir.exists() or not any(qty_samples_dir.rglob("*.png")):
        print("[Qty-ML] Bootstrapping real quantity crops from collected 4K gameplay samples...")
        nq = harvest_qty_from_existing_crops(catalog, samples_dir, qty_samples_dir)
        print(f"[Qty-ML] Extracted {nq} real quantity crops")

    print(f"\n[1/3] Training FruitMLClassifier (93 items + '__background__' Hard Negatives)...")
    _, f_metrics = FruitMLClassifier.train(
        catalog=catalog,
        model_path=fruit_model_path,
        samples_dir=samples_dir,
        synth_per_class=args.synth_per_class,
        epochs=args.epochs,
        verbose=True,
    )
    print(f"      Saved: {fruit_model_path} ({fruit_model_path.stat().st_size / 1024:.1f} KB) | {f_metrics}")

    print(f"\n[2/3] Training QuantityMLClassifier (instant stack counts 1..20)...")
    _, q_metrics = QuantityMLClassifier.train(
        model_path=qty_model_path,
        qty_samples_dir=qty_samples_dir,
        synth_per_class=100,
        epochs=60,
        verbose=True,
    )
    print(f"      Saved: {qty_model_path} ({qty_model_path.stat().st_size / 1024:.1f} KB) | {q_metrics}")

    print(f"\n[3/3] Training TradeSlotMLClassifier (instant TREASURE TRADE white-bg slots)...")
    _, t_metrics = TradeSlotMLClassifier.train(
        catalog=catalog,
        model_path=trade_model_path,
        trade_samples_dir=trade_samples_dir,
        synth_per_class=30,
        epochs=55,
        verbose=True,
    )
    print(f"      Saved: {trade_model_path} ({trade_model_path.stat().st_size / 1024:.1f} KB) | {t_metrics}")
    print("\n[DONE] If run.bat is already open, it will HOT-RELOAD all 3 models automatically in ~3s!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
