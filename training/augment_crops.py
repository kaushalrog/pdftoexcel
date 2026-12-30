"""Realistic scan augmentations strictly on the training split (never val/test)."""

import argparse
import io
import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

try:
    import cv2
except ImportError:
    cv2 = None


def augment_image(pil_img: Image.Image, rng: random.Random) -> Image.Image:
    img = pil_img.convert("RGB")

    # 1. Slight rotation / skew (-2.5 to +2.5 deg)
    angle = rng.uniform(-2.5, 2.5)
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(255, 255, 255))

    # 2. Brightness / contrast variation (faded or over-exposed scans)
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.82, 1.12))
    img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.75, 1.25))

    # 3. Occasional mild Gaussian blur
    if rng.random() < 0.5:
        img = img.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.3, 0.9)))

    # 4. Mild salt/gaussian sensor noise
    arr = np.array(img, dtype=np.float32)
    noise = rng.gauss(0, rng.uniform(2.0, 8.0))
    arr += np.random.default_rng(rng.randint(0, 10**9)).normal(0, abs(noise), arr.shape)
    arr = np.clip(arr, 0, 255).astype(np.uint8)

    # 5. Occasional faint diagonal streak (simulating watermark/stamp bleed)
    out = Image.fromarray(arr)
    if rng.random() < 0.35:
        h, w = arr.shape[:2]
        if cv2 is not None:
            overlay = arr.copy()
            cv2.line(overlay, (0, h), (w, 0), (190, 190, 190), thickness=rng.randint(2, 5))
            alpha = rng.uniform(0.15, 0.35)
            out = Image.fromarray(cv2.addWeighted(overlay, alpha, arr, 1.0 - alpha, 0))
        else:
            overlay = out.copy()
            ImageDraw.Draw(overlay).line((0, h, w, 0), fill=(190, 190, 190), width=rng.randint(2, 5))
            out = Image.blend(out, overlay, alpha=rng.uniform(0.15, 0.35))

    # 6. JPEG compression artifact round-trip
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=rng.randint(55, 88))
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description="Augment training split images for scan robustness")
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--copies", type=int, default=2, help="Augmented copies per training image")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    qwen_train = args.dataset_dir / "qwen_train.jsonl"
    if not qwen_train.exists():
        raise SystemExit(f"Missing {qwen_train}. Run prepare_dataset.py first.")

    aug_dir = args.dataset_dir / "images" / "train_aug"
    aug_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = args.dataset_dir / "qwen_train_aug.jsonl"

    orig_lines = [line for line in qwen_train.read_text(encoding="utf-8").splitlines() if line.strip()]
    added = 0
    with open(out_jsonl, "w", encoding="utf-8") as f:
        for line in orig_lines:
            f.write(line + "\n")
            sample = json.loads(line)
            src = Path(sample["image"])
            if not src.exists():
                continue
            pil_img = Image.open(src)
            for k in range(args.copies):
                aug_img = augment_image(pil_img, rng)
                dest = aug_dir / f"{src.stem}__aug{k+1}.png"
                aug_img.save(dest)
                aug_sample = dict(sample)
                aug_sample["id"] = f"{sample['id']}_aug{k+1}"
                aug_sample["image"] = str(dest)
                f.write(json.dumps(aug_sample, ensure_ascii=False) + "\n")
                added += 1

    print(json.dumps({"original": len(orig_lines), "augmented_added": added, "output": str(out_jsonl)}, indent=2))


if __name__ == "__main__":
    main()
