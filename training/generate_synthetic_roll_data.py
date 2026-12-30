"""Generate synthetic English electoral-roll training documents for pipeline testing.

Creates <output-dir>/<doc_id>/{voters.xlsx, crops/*.png} matching the exact schema
expected by training/prepare_dataset.py so the entire split -> augment -> eval loop
can be verified locally before plugging in real labeled PDFs.
"""

import argparse
import random
from pathlib import Path

import openpyxl
from PIL import Image, ImageDraw, ImageFont

FIRST_NAMES_M = [
    "Ramesh", "Arjun", "Vikram", "Suresh", "Rajesh", "Kiran", "Mahesh", "Karthik",
    "Prakash", "Sanjay", "Rohan", "Nikhil", "Vivek", "Harish", "Deepak", "Mohan",
]
FIRST_NAMES_F = [
    "Priya", "Ananya", "Kavitha", "Lakshmi", "Divya", "Sneha", "Meena", "Sunita",
    "Rekha", "Pooja", "Swathi", "Neha", "Asha", "Bhavna", "Radha", "Geetha",
]
LAST_NAMES = [
    "Kumar", "Sharma", "Reddy", "Rao", "Singh", "Nair", "Patel", "Verma",
    "Gupta", "Iyer", "Menon", "Joshi", "Yadav", "Babu", "Prasad", "Choudhary",
]
PREFIXES = ["ABC", "XYZ", "TSD", "APG", "KAE", "TNB", "MHR", "DLN", "KLR", "WBP"]


def load_font(size: int):
    for candidate in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_card(rec: dict, rng: random.Random) -> Image.Image:
    w, h = 560, 230
    bg = rng.randint(246, 255)
    img = Image.new("RGB", (w, h), (bg, bg, bg))
    draw = ImageDraw.Draw(img)

    font_b = load_font(19)
    font_r = load_font(17)
    font_s = load_font(14)

    # Outer border
    draw.rectangle((4, 4, w - 5, h - 5), outline=(20, 20, 20), width=2)
    # Serial box
    draw.rectangle((14, 14, 96, 46), outline=(20, 20, 20), width=2)
    draw.text((34, 19), rec["Serial No"], fill=(10, 10, 10), font=font_b)
    # EPIC / Voter ID
    draw.text((w - 165, 19), rec["Voter ID"], fill=(10, 10, 10), font=font_b)
    # Photo placeholder
    draw.rectangle((w - 118, 56, w - 18, h - 18), outline=(40, 40, 40), width=2)
    draw.text((w - 92, h // 2 + 4), "Photo", fill=(90, 90, 90), font=font_s)

    # Fields
    draw.text((18, 60), f"Name : {rec['Name']}", fill=(15, 15, 15), font=font_r)
    draw.text((18, 92), f"Father's Name : {rec['Father Name']}", fill=(15, 15, 15), font=font_r)
    draw.text((18, 124), f"House Number : {rec['House No']}", fill=(15, 15, 15), font=font_r)
    draw.text((18, 156), f"Age : {rec['Age']}   Gender : {rec['Gender']}", fill=(15, 15, 15), font=font_r)
    return img


def make_record(serial: int, rng: random.Random) -> dict:
    gender = rng.choice(["Male", "Female"])
    fn = rng.choice(FIRST_NAMES_M if gender == "Male" else FIRST_NAMES_F)
    ln = rng.choice(LAST_NAMES)
    father_fn = rng.choice(FIRST_NAMES_M)
    epic = f"{rng.choice(PREFIXES)}{rng.randint(1000000, 9999999)}"
    hno = f"{rng.randint(1, 35)}-{rng.randint(1, 12)}-{rng.randint(1, 250)}"
    return {
        "Serial No": str(serial),
        "Voter ID": epic,
        "Name": f"{fn} {ln}",
        "Father Name": f"{father_fn} {ln}",
        "House No": hno,
        "Age": str(rng.randint(18, 86)),
        "Gender": gender,
    }


def main():
    parser = argparse.ArgumentParser(description="Generate synthetic English electoral roll dataset")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--docs", type=int, default=20, help="Number of synthetic roll documents")
    parser.add_argument("--cards-per-doc", type=int, default=6)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    headers = ["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"]

    for d_idx in range(1, args.docs + 1):
        doc_dir = args.output_dir / f"synth_roll_{d_idx:03d}"
        crops_dir = doc_dir / "crops"
        crops_dir.mkdir(parents=True, exist_ok=True)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Voters"
        ws.append(headers)

        for c_idx in range(1, args.cards_per_doc + 1):
            rec = make_record(c_idx, rng)
            ws.append([rec[h] for h in headers])
            img = render_card(rec, rng)
            img.save(crops_dir / f"P001_C{c_idx:02d}.png")

        wb.save(doc_dir / "voters.xlsx")

    print(f"Generated {args.docs} docs ({args.docs * args.cards_per_doc} cards) in {args.output_dir}")


if __name__ == "__main__":
    main()
