"""Versioned Layout Profiles & Structural Fingerprinting (Milestone 2)."""

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field
from PIL import Image, ImageDraw
import pytesseract

from src.config import BASE_DIR, TESSERACT_CMD
from src.db.sqlite_store import SQLiteStore
from src.layout_detector import LayoutDetector
from src.pdf_processor import PDFProcessor

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class LayoutProfile(BaseModel):
    """Defines grid hints, relative card zone heuristics, printed labels, marks, and summary cues for a layout."""

    profile_id: str
    version: str
    description: str = ""
    state_hint: str = "GENERIC"
    language: str = "eng"
    script: str = "Latin"
    approved: bool = False
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    fingerprint_rules: Dict[str, Any] = Field(default_factory=dict)
    grid_shape: Dict[str, Any] = Field(default_factory=dict)
    card_zones: Dict[str, Any] = Field(default_factory=dict)
    labels_config_path: str = "config/labels.json"
    deletion_marks: Dict[str, Any] = Field(default_factory=dict)
    summary_format: Dict[str, Any] = Field(default_factory=dict)


class ProfileMatchResult(BaseModel):
    matched: bool
    requires_approval: bool = False
    fingerprint: str = ""
    profile: Optional[LayoutProfile] = None
    match_score: float = 0.0
    evidence: str = ""
    sample_crop_paths: List[str] = Field(default_factory=list)


class LayoutProfileManager:
    """
    Detects layout profile from the first pages of a PDF.
    Never automatically applies an unapproved profile: proposes one with sample crops for confirmation.
    """

    def __init__(
        self,
        store: SQLiteStore,
        profiles_dir: Optional[Path] = None,
        layout_detector: Optional[LayoutDetector] = None,
    ):
        self.store = store
        self.profiles_dir = Path(profiles_dir or (BASE_DIR / "config" / "profiles"))
        self.layout_detector = layout_detector or LayoutDetector()
        self._load_disk_profiles()

    def _load_disk_profiles(self) -> None:
        if not self.profiles_dir.exists():
            return
        for pfile in sorted(self.profiles_dir.glob("*.json")):
            try:
                data = json.loads(pfile.read_text(encoding="utf-8"))
                prof = LayoutProfile(**data)
                fp = self._compute_rules_fingerprint(prof.fingerprint_rules, prof.script)
                self.store.upsert_layout_profile(
                    profile_id=prof.profile_id,
                    version=prof.version,
                    profile_dict=prof.model_dump(),
                    fingerprint=fp,
                    approved=prof.approved,
                    approved_by=prof.approved_by,
                )
            except Exception:
                continue

    @staticmethod
    def _compute_rules_fingerprint(rules: Dict[str, Any], script: str) -> str:
        payload = json.dumps({"rules": rules, "script": script}, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _detect_script_and_sample_text(img: Image.Image) -> Tuple[str, str]:
        try:
            w, h = img.size
            crop = img.crop((0, 0, w, int(h * 0.45)))
            txt = pytesseract.image_to_string(crop, lang="eng", config="--psm 6").strip()
        except Exception:
            txt = ""
        ascii_letters = sum(1 for c in txt if c.isascii() and c.isalpha())
        total_letters = sum(1 for c in txt if c.isalpha())
        script = "Latin" if (total_letters == 0 or ascii_letters / max(1, total_letters) >= 0.70) else "Non-Latin"
        return script, txt

    def fingerprint_pdf(
        self,
        pdf_path: Path,
        sample_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Extract layout fingerprint purely from content in the first few pages (no hardcoded page indices)."""
        with PDFProcessor(pdf_path) as proc:
            total = len(proc)
            if total == 0:
                raise ValueError("Empty PDF has zero pages")

            first_page_img: Optional[Image.Image] = None
            first_grid_img: Optional[Image.Image] = None
            first_grid_cards: List[Dict[str, Any]] = []
            first_grid_page = 1
            sample_texts: List[str] = []
            page_aspect = 0.0

            scan_limit = min(total, 6)
            for idx in range(scan_limit):
                img, _ = proc.render_page(idx, dpi=200)
                if idx == 0:
                    page_aspect = round(img.width / float(max(1, img.height)), 3)
                    first_page_img = img
                script_i, txt_i = self._detect_script_and_sample_text(img)
                if txt_i:
                    sample_texts.append(txt_i)
                cards = self.layout_detector.detect_active_cards(img, page_num=idx + 1, deskew=True)
                if len(cards) >= 3 and first_grid_img is None:
                    first_grid_img = img
                    first_grid_cards = cards
                    first_grid_page = idx + 1
                    break

            cols_detected = 0
            med_card_aspect = 0.0
            if first_grid_cards:
                cols_detected = len({c["col_idx"] for c in first_grid_cards})
                aspects = [c["bbox"][2] / float(max(1, c["bbox"][3])) for c in first_grid_cards]
                med_card_aspect = round(float(sorted(aspects)[len(aspects) // 2]), 3)

            combined_txt = "\n".join(sample_texts)
            ascii_letters = sum(1 for c in combined_txt if c.isascii() and c.isalpha())
            total_letters = sum(1 for c in combined_txt if c.isalpha())
            script = "Latin" if (total_letters == 0 or ascii_letters / max(1, total_letters) >= 0.70) else "Non-Latin"

            sample_crops: List[str] = []
            if sample_dir is not None:
                sdir = Path(sample_dir)
                sdir.mkdir(parents=True, exist_ok=True)
                if first_grid_img is not None and first_grid_cards:
                    overlay_p = sdir / f"sample_grid_p{first_grid_page:03d}.png"
                    self.layout_detector.draw_debug_boxes(
                        first_grid_img,
                        first_grid_cards,
                        output_path=overlay_p,
                        page_label=f"Proposed Layout Fingerprint p{first_grid_page} ({cols_detected} cols)",
                    )
                    sample_crops.append(str(overlay_p))

                    bx, by, bw, bh = first_grid_cards[0]["bbox"]
                    c_img = first_grid_img.crop((bx, by, bx + bw, by + bh))
                    c_path = sdir / "sample_card_proposed_zones.png"
                    draw = ImageDraw.Draw(c_img)
                    draw.rectangle([2, 2, int(bw * 0.45), int(bh * 0.27)], outline=(0, 120, 255), width=2)
                    draw.rectangle([int(bw * 0.46), 2, bw - 2, int(bh * 0.27)], outline=(220, 100, 0), width=2)
                    draw.rectangle([2, int(bh * 0.28), int(bw * 0.735), bh - 2], outline=(0, 170, 0), width=2)
                    c_img.save(str(c_path))
                    sample_crops.append(str(c_path))
                elif first_page_img is not None:
                    fallback_p = sdir / "sample_page_p001.png"
                    first_page_img.save(str(fallback_p))
                    sample_crops.append(str(fallback_p))

            fp_obj = {
                "page_aspect": page_aspect,
                "cols_detected": cols_detected,
                "med_card_aspect": med_card_aspect,
                "script": script,
            }
            fp_hash = hashlib.sha256(json.dumps(fp_obj, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            return {
                "fingerprint": fp_hash,
                "page_aspect": page_aspect,
                "cols_detected": cols_detected,
                "med_card_aspect": med_card_aspect,
                "script": script,
                "sample_text": combined_txt,
                "first_grid_page": first_grid_page,
                "cards_on_first_grid": len(first_grid_cards),
                "sample_crops": sample_crops,
            }

    def match_or_propose(
        self,
        pdf_path: Path,
        sample_dir: Optional[Path] = None,
    ) -> ProfileMatchResult:
        """
        Match detected PDF layout against APPROVED profiles only.
        If none matches cleanly, propose a new unapproved profile (approved=False) with sample crops.
        """
        fp_info = self.fingerprint_pdf(pdf_path, sample_dir=sample_dir)
        approved_list = self.store.get_approved_profiles()

        best_score = 0.0
        best_profile: Optional[LayoutProfile] = None
        best_reason = ""

        upper_sample = fp_info["sample_text"].upper()
        for entry in approved_list:
            prof = LayoutProfile(**entry["profile"])
            if not prof.approved:
                continue
            if entry.get("fingerprint") and entry["fingerprint"] == fp_info["fingerprint"]:
                best_score = 1.0
                best_profile = prof
                best_reason = f"exact fingerprint={fp_info['fingerprint']}"
                break
            rules = prof.fingerprint_rules or {}
            score = 0.0
            reasons = []

            ar_min, ar_max = rules.get("page_aspect_ratio_range", [0.0, 99.0])
            if ar_min <= fp_info["page_aspect"] <= ar_max:
                score += 0.30
                reasons.append(f"aspect={fp_info['page_aspect']}")

            if fp_info["script"] == prof.script:
                score += 0.25
                reasons.append(f"script={prof.script}")

            exp_cols = int(rules.get("expected_cols", 0))
            if exp_cols and fp_info["cols_detected"] == exp_cols:
                score += 0.25
                reasons.append(f"cols={exp_cols}")

            kws = rules.get("header_keywords", [])
            hits = sum(1 for kw in kws if kw.upper() in upper_sample)
            if kws and hits >= 2:
                score += 0.20 * min(1.0, hits / max(2, len(kws) // 2))
                reasons.append(f"kw_hits={hits}")

            if score > best_score:
                best_score = score
                best_profile = prof
                best_reason = ", ".join(reasons)

        if best_profile is not None and best_score >= 0.70:
            return ProfileMatchResult(
                matched=True,
                requires_approval=False,
                fingerprint=fp_info["fingerprint"],
                profile=best_profile,
                match_score=round(best_score, 3),
                evidence=f"Matched approved profile {best_profile.profile_id} v{best_profile.version} ({best_reason})",
                sample_crop_paths=fp_info["sample_crops"],
            )

        # No approved profile matches -> propose new UNAPPROVED profile (never auto-apply!)
        proposed_id = f"proposed_{fp_info['script'].lower()}_{fp_info['cols_detected'] or 'unk'}col_{fp_info['fingerprint'][:8]}"
        proposed = LayoutProfile(
            profile_id=proposed_id,
            version="0.1.0-proposed",
            description=f"Auto-proposed layout ({fp_info['cols_detected']} cols, script={fp_info['script']}, aspect={fp_info['page_aspect']})",
            state_hint="UNKNOWN",
            language="eng" if fp_info["script"] == "Latin" else "und",
            script=fp_info["script"],
            approved=False,
            fingerprint_rules={
                "page_aspect_ratio_range": [round(fp_info["page_aspect"] - 0.06, 2), round(fp_info["page_aspect"] + 0.06, 2)],
                "expected_cols": fp_info["cols_detected"],
                "card_aspect_range": [round(max(0.5, fp_info["med_card_aspect"] - 0.5), 2), round(fp_info["med_card_aspect"] + 0.5, 2)] if fp_info["med_card_aspect"] else [1.5, 3.5],
            },
            grid_shape={"expected_cols": max(1, fp_info["cols_detected"])},
            card_zones={
                "header_height_ratio": 0.27,
                "serial_box_max_x_ratio": 0.45,
                "photo_side": "right",
                "details_right_limit_ratio": 0.735,
            },
        )
        self.store.upsert_layout_profile(
            profile_id=proposed.profile_id,
            version=proposed.version,
            profile_dict=proposed.model_dump(),
            fingerprint=fp_info["fingerprint"],
            approved=False,
            sample_crops=fp_info["sample_crops"],
        )
        return ProfileMatchResult(
            matched=False,
            requires_approval=True,
            fingerprint=fp_info["fingerprint"],
            profile=proposed,
            match_score=round(best_score, 3),
            evidence=f"No approved layout matched cleanly (best={best_score:.2f}); proposed unapproved profile '{proposed_id}' with sample crops",
            sample_crop_paths=fp_info["sample_crops"],
        )

    def approve_profile(self, profile_id: str, version: str, reviewer: str) -> LayoutProfile:
        ok = self.store.approve_layout_profile(profile_id, version, reviewer)
        if not ok:
            raise KeyError(f"Profile {profile_id} v{version} not found")
        rec = self.store.get_layout_profile(profile_id, version)
        return LayoutProfile(**rec["profile"])
