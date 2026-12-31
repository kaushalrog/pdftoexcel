"""Milestone 7 & 8 tests: PDF-isolated training datasets, ONNX parity + locked-test deployment gate, LayoutLMv3 & Stage-3 VLM keep/reject evaluation."""

from pathlib import Path
import numpy as np
from PIL import Image

from src.db.sqlite_store import SQLiteStore
from src.feedback.correction_store import CorrectionStore
from src.training.dataset_gate import OCRAndYOLOTrainingPipeline, ONNXParityAndDeploymentGate
from src.training.experiments import ExperimentBenchmark


def test_training_dataset_builder_and_strict_pdf_split_threshold(tmp_path):
    store = SQLiteStore(tmp_path / "m7.db")
    cstore = CorrectionStore(store=store, feedback_dir=tmp_path / "fb")
    crop_p = tmp_path / "line.png"
    Image.new("RGB", (180, 40), "white").save(crop_p)

    cstore.save_feedback("pdf_a.pdf", "hash_pdf_a", 3, 1, "Name", "EDIT_APPROVE", "RAO", "RAO R", crop_src_path=crop_p)
    cstore.save_feedback("pdf_b.pdf", "hash_pdf_b", 4, 2, "House No", "REJECT", "1-1", "1-1", crop_src_path=crop_p)

    pipe = OCRAndYOLOTrainingPipeline(cstore, work_dir=tmp_path / "train_out")
    ocr_ds = pipe.build_ocr_recognition_dataset(min_train_lines=500)
    # Rejected samples must not leak into training; small dataset cleanly blocked from production deploy
    total_exported = sum(ocr_ds["counts"].values())
    assert total_exported == 1
    assert ocr_ds["ready_for_production_finetune"] is False

    yolo_ds = pipe.build_yolo_dataset(
        [{"pdf_sha256": "hash_pdf_a", "image_path": str(crop_p), "width": 1000, "height": 1400, "boxes": [(40, 80, 300, 120)]}],
        min_pages=300,
    )
    assert Path(yolo_ds["data_yaml"]).exists()
    assert yolo_ds["ready_for_production_training"] is False


def test_onnx_parity_and_locked_test_deployment_gate():
    pt_out = [np.array([[0.1, 0.9], [0.8, 0.2]], dtype=np.float32)]
    onnx_ok = [np.array([[0.100001, 0.899999], [0.8, 0.2]], dtype=np.float32)]
    onnx_bad = [np.array([[0.6, 0.4], [0.2, 0.8]], dtype=np.float32)]

    p1 = ONNXParityAndDeploymentGate.check_onnx_parity(pt_out, onnx_ok, ["WWB123"], ["WWB123"])
    assert p1["passed"] is True
    p2 = ONNXParityAndDeploymentGate.check_onnx_parity(pt_out, onnx_bad, ["WWB123"], ["WWB128"])
    assert p2["passed"] is False

    base = {"full_row_exact_pct": 87.72, "columns": {"House No": {"auto_accept_error_rate_pct": 0.0}}}
    better = {"full_row_exact_pct": 92.50, "columns": {"House No": {"auto_accept_error_rate_pct": 0.0}}}
    regressed_aa = {"full_row_exact_pct": 92.50, "columns": {"House No": {"auto_accept_error_rate_pct": 2.0}}}

    assert ONNXParityAndDeploymentGate.should_deploy(base, better)["deploy"] is True
    assert ONNXParityAndDeploymentGate.should_deploy(base, base)["deploy"] is False
    assert ONNXParityAndDeploymentGate.should_deploy(base, regressed_aa)["deploy"] is False


def test_milestone8_layoutlmv3_and_vlm_stage3_keep_or_reject():
    env = ExperimentBenchmark.check_environment_capabilities()
    assert "cuda_available" in env

    exp_rej = ExperimentBenchmark.evaluate_layoutlmv3_experiment(94.44, 93.80)
    assert exp_rej["verdict"] == "REJECT"
    exp_keep = ExperimentBenchmark.evaluate_layoutlmv3_experiment(84.0, 91.5)
    assert exp_keep["verdict"] == "KEEP"

    tie_res = ExperimentBenchmark.run_stage3_vlm_tiebreak_eval([
        {"truth": "5-36/B", "engine1": "5-34/8", "engine2": "5-36/B", "vlm_output": "5-36/B"},
        {"truth": "1-12", "engine1": "1-12", "engine2": "1-18", "vlm_output": "9-99"},  # VLM hallucination blocked!
    ])
    assert tie_res["resolved_correct_stage3"] == 1
    assert tie_res["hallucinations_blocked"] == 1
