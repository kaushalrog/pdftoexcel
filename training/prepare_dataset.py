"""Build leakage-free train/val/test datasets from reviewed voters.xlsx + crops/."""

import argparse
import json
import random
import shutil
from pathlib import Path
from typing import Dict, List, Tuple

import openpyxl

EXPECTED_COLS = [
    "Serial No",
    "Voter ID",
    "Name",
    "Father Name",
    "House No",
    "Age",
    "Gender",
]

PROMPT_TEXT = (
    "Extract this Indian electoral roll voter card as strict JSON with keys: "
    'serial_no, voter_id, name, father_name, house_no, age, gender. '
    'Return "" for any blank or unreadable field. Do not guess.'
)


def _norm(val) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _read_voters_xlsx(xlsx_path: Path) -> List[Dict[str, str]]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb["Voters"] if "Voters" in wb.sheetnames else wb.active
    headers = [_norm(cell.value) for cell in ws[1]]
    col_map = {h: i for i, h in enumerate(headers)}
    rows: List[Dict[str, str]] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        item = {}
        for c in EXPECTED_COLS:
            idx = col_map.get(c)
            item[c] = _norm(row[idx]) if idx is not None and idx < len(row) else ""
        rows.append(item)
    return rows


def _find_crop_for_row(crops_dir: Path, sorted_crops: List[Path], row_idx: int, serial_no: str) -> Path | None:
    if not sorted_crops:
        return None
    if row_idx < len(sorted_crops):
        return sorted_crops[row_idx]
    for p in sorted_crops:
        if serial_no and serial_no in p.stem:
            return p
    return None


def _split_docs(docs: List[Path], seed: int, train_ratio: float, val_ratio: float) -> Dict[str, List[Path]]:
    rng = random.Random(seed)
    shuffled = list(docs)
    rng.shuffle(shuffled)
    n = len(shuffled)
    if n == 1:
        return {"train": shuffled, "val": [], "test": []}
    if n == 2:
        return {"train": [shuffled[0]], "val": [shuffled[1]], "test": []}
    n_train = max(1, int(round(n * train_ratio)))
    n_val = max(1, int(round(n * val_ratio)))
    if n_train + n_val >= n:
        n_train = max(1, n - 2)
        n_val = 1
    return {
        "train": shuffled[:n_train],
        "val": shuffled[n_train:n_train + n_val],
        "test": shuffled[n_train + n_val:],
    }


def main():
    parser = argparse.ArgumentParser(description="Prepare train/val/test datasets by PDF document")
    parser.add_argument("--input-dir", type=Path, required=True, help="Folder of <doc_id>/{voters.xlsx, crops/}")
    parser.add_argument("--output-dir", type=Path, required=True, help="Output dataset directory")
    parser.add_argument("--lang", type=str, default="eng", help="Language tag: eng | tel | tam | kan | mal | multi")
    parser.add_argument("--train-ratio", type=float, default=0.80)
    parser.add_argument("--val-ratio", type=float, default=0.10)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    doc_dirs = sorted(
        d for d in args.input_dir.iterdir()
        if d.is_dir() and (d / "voters.xlsx").exists() and (d / "crops").is_dir()
    )
    if not doc_dirs:
        raise SystemExit(f"No valid <doc_id>/{{voters.xlsx, crops/}} folders found in {args.input_dir}")

    splits = _split_docs(doc_dirs, args.seed, args.train_ratio, args.val_ratio)
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)

    counts: Dict[str, int] = {"train": 0, "val": 0, "test": 0}
    manifest_docs: Dict[str, List[str]] = {}

    for split_name, docs in splits.items():
        manifest_docs[split_name] = [d.name for d in docs]
        img_out_dir = out / "images" / split_name
        img_out_dir.mkdir(parents=True, exist_ok=True)

        qwen_path = out / f"qwen_{split_name}.jsonl"
        paddle_path = out / f"paddle_{split_name}.txt"

        with open(qwen_path, "w", encoding="utf-8") as qf, open(paddle_path, "w", encoding="utf-8") as pf:
            for doc in docs:
                rows = _read_voters_xlsx(doc / "voters.xlsx")
                crops = sorted((doc / "crops").glob("*.png"))
                for idx, row in enumerate(rows):
                    crop = _find_crop_for_row(doc / "crops", crops, idx, row["Serial No"])
                    if crop is None:
                        continue
                    dest_name = f"{doc.name}__{crop.name}"
                    dest_img = img_out_dir / dest_name
                    shutil.copy2(crop, dest_img)

                    target_json = {
                        "serial_no": row["Serial No"],
                        "voter_id": row["Voter ID"],
                        "name": row["Name"],
                        "father_name": row["Father Name"],
                        "house_no": row["House No"],
                        "age": row["Age"],
                        "gender": row["Gender"],
                    }
                    qwen_sample = {
                        "id": f"{doc.name}_{idx+1:04d}",
                        "doc_id": doc.name,
                        "lang": args.lang,
                        "image": str(dest_img),
                        "messages": [
                            {"role": "user", "content": PROMPT_TEXT},
                            {"role": "assistant", "content": json.dumps(target_json, ensure_ascii=False)},
                        ],
                    }
                    qf.write(json.dumps(qwen_sample, ensure_ascii=False) + "\n")

                    # PaddleOCR tab-separated label file (for whole-card / text-line baselines)
                    flat_label = " | ".join(f"{k}: {v}" for k, v in target_json.items() if v)
                    pf.write(f"images/{split_name}/{dest_name}\t{flat_label}\n")
                    counts[split_name] += 1

    manifest = {
        "lang": args.lang,
        "seed": args.seed,
        "docs": manifest_docs,
        "sample_counts": counts,
        "total_samples": sum(counts.values()),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
