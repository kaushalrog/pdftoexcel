"""Milestone 4 tests: Script-aware dual OCR evidence, 4-stage decision rules, and label+position extraction."""

from src.extraction.label_position_extractor import LabelPositionExtractor
from src.ocr.dual_ocr import DualOCREngine
from src.ocr.script_config import LineEvidence, resolve_tesseract_lang


def test_script_resolution_reports_missing_local_lang_explicitly():
    lang, ready, note = resolve_tesseract_lang("Telugu", installed_langs=["eng", "osd"])
    assert lang == "eng"
    assert ready is False
    assert "tel" in note

    lang2, ready2, _ = resolve_tesseract_lang("Telugu", installed_langs=["eng", "tel"])
    assert lang2 == "tel+eng"
    assert ready2 is True


def test_decide_field_value_four_stages_no_guessing():
    ok_house = lambda v: bool(v and len(v) >= 2)

    # Stage 1: Engine 1 & Engine 2 agree & valid -> AUTO_ACCEPTED
    d1 = DualOCREngine.decide_field_value("5-36/B", "5-36/B", [], ok_house)
    assert d1["status"] == "AUTO_ACCEPTED"
    assert d1["stage"] == "STAGE1_ENGINE_AGREEMENT"
    assert d1["value"] == "5-36/B"

    # Stage 2 conflict guard: Tesseract variants agree on 5-34/8 but RapidOCR valid read says 5-36/B -> NEEDS_REVIEW (no silent auto-accept error!)
    d2 = DualOCREngine.decide_field_value("5-34/8", "5-36/B", ["5-34/8"], ok_house, require_cross_engine_for_ambiguous=True)
    assert d2["status"] == "NEEDS_REVIEW"
    assert set(d2["alternatives"]) == {"5-34/8", "5-36/B"}

    # Stage 3: VLM tie-break accepts ONLY if it strictly matches an OCR candidate & passes check
    d3_match = DualOCREngine.decide_field_value("5-34/8", "5-36/B", ["5-34/8"], ok_house, vlm_candidate="5-36/B")
    assert d3_match["status"] == "AUTO_ACCEPTED"
    assert d3_match["stage"] == "STAGE3_VLM_TIEBREAK"
    assert d3_match["value"] == "5-36/B"

    # Hallucinated VLM candidate NOT present in OCR readings MUST be rejected!
    d3_halluc = DualOCREngine.decide_field_value("5-34/8", "5-36/B", [], ok_house, vlm_candidate="9-99/Z")
    assert d3_halluc["status"] == "NEEDS_REVIEW"
    assert d3_halluc["value"] != "9-99/Z"

    # Blank -> MISSING
    d4 = DualOCREngine.decide_field_value("", "", [], ok_house)
    assert d4["status"] == "MISSING"


def test_label_position_extractor_handles_spaced_labels_plus_artifacts_and_unicode():
    lpe = LabelPositionExtractor()
    # Mixed Unicode Devanagari/English lines out of bounding-box order + noisy separator '+:' + spaced label prefix
    ev = [
        LineEvidence(text="Age : 34   Gender : Male", confidence=92.0, bbox=(10, 120, 280, 24)),
        LineEvidence(text="Name +: राजेश कुमार", confidence=88.0, bbox=(10, 10, 250, 24)),
        LineEvidence(text="Husban ds Name: SUNIL", confidence=90.0, bbox=(10, 40, 260, 24)),
        LineEvidence(text="House Nu mber: 04-12/A", confidence=91.0, bbox=(10, 80, 260, 24)),
    ]
    parsed = lpe.extract_from_evidence("", line_evidences=ev)
    assert parsed["name"] == "राजेश कुमार"
    assert parsed["house_no"] == "04-12/A"
    assert parsed["age"] == 34
    assert parsed["gender"].value == "Male"
