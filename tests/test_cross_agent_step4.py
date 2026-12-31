"""Step 4 unit tests for VLM tie-break benchmark and Keep/Reject enforcement."""

from src.cross_verifier_agent.tools import CrossVerificationTools
from src.cross_verifier_agent.vlm_benchmark import evaluate_step4_vision_model


def test_step4_vlm_keep_when_tiebreak_helps_with_zero_errors():
    def good_vlm(img, field_name, ocr_candidates):
        if field_name == "Gender" and "Male" in ocr_candidates:
            return "Male"
        if field_name == "Voter ID" and "WWB1650860" in ocr_candidates:
            return "WWB1650860"
        # Adversarial hallucination NOT in OCR candidates -> must be blocked!
        return "INVENTED_VALUE"

    tools = CrossVerificationTools(vision_callable=good_vlm)
    cases = [
        {"column_name": "Gender", "truth": "Male", "ocr_candidates": ["Male", "Maile"]},
        {"column_name": "Voter ID", "truth": "WWB1650860", "ocr_candidates": ["WWB1650860", "WW/B1650860"]},
        {"column_name": "Name", "truth": "RAJU", "ocr_candidates": ["RAJU", "RAJI"]},
    ]
    res = evaluate_step4_vision_model(tools, cases)
    assert res["ocr_only_resolved"] == 0
    assert res["with_vlm_resolved"] == 2
    assert res["vlm_added_errors"] == 0
    assert res["hallucinations_blocked"] == 1
    assert res["verdict"] == "KEEP"


def test_step4_vlm_reject_when_errors_added_or_unavailable():
    def bad_vlm(img, field_name, ocr_candidates):
        return "Female"  # Confirms wrong OCR distractor

    tools_bad = CrossVerificationTools(vision_callable=bad_vlm)
    res_bad = evaluate_step4_vision_model(
        tools_bad,
        [{"column_name": "Gender", "truth": "Male", "ocr_candidates": ["Male", "Female"]}],
    )
    assert res_bad["vlm_added_errors"] == 1
    assert res_bad["verdict"] == "REJECT"

    tools_none = CrossVerificationTools(vision_callable=None, ollama_vision_model=None)
    res_none = evaluate_step4_vision_model(
        tools_none,
        [{"column_name": "Gender", "truth": "Male", "ocr_candidates": ["Male"]}],
    )
    assert res_none["verdict"] == "REJECT"
