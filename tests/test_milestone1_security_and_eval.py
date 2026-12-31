"""Milestone 1 tests: Security / PII-safe logging, .gitignore hygiene, and evaluation metrics."""

import logging
from pathlib import Path
from src.evaluation.metrics import (
    VOTER_COLUMNS,
    char_error_rate,
    evaluate_against_ground_truth,
    word_error_rate,
)
from src.security.logging_filter import PIIRedactingFilter, redact_pii


def test_pii_redaction_filter_scrubs_epics_names_and_labels(caplog):
    flt = PIIRedactingFilter()
    logger = logging.getLogger("test.pii")
    logger.addFilter(flt)
    with caplog.at_level(logging.INFO, logger="test.pii"):
        logger.info("Processing job=abc123 page=3 card=14 Name: RAMESH NAIDU Voter ID: WWB0143784 House Number: 4-78")
    msg = caplog.records[-1].getMessage()
    assert "RAMESH NAIDU" not in msg
    assert "WWB0143784" not in msg
    assert "4-78" not in msg
    assert "job=abc123 page=3 card=14" in msg


def test_redact_pii_preserves_counts_and_removes_dict_fields():
    raw = "{'voter_id': 'HSW2049013', 'name': 'TEST VOTER', 'page_no': 3, 'card_count': 30}"
    cleaned = redact_pii(raw)
    assert "HSW2049013" not in cleaned
    assert "TEST VOTER" not in cleaned
    assert "'card_count': 30" in cleaned


def test_gitignore_blocks_sensitive_artifacts():
    root = Path(__file__).resolve().parent.parent
    gi = (root / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("*.pdf", "*.xlsx", "*.db", "*.sqlite", "crops/", "data/", "models/", "logs/", "training/"):
        assert pattern in gi, f"Missing gitignore rule: {pattern}"


def test_cer_wer_and_column_evaluation():
    assert char_error_rate("ABC", "ABC") == 0.0
    assert word_error_rate("K RAJINI", "K RAJINI") == 0.0
    assert round(char_error_rate("WWBO123", "WWB0123"), 4) == round(1 / 7, 4)

    gt = [
        {
            "pdf": "sample.pdf",
            "page_no": 3,
            "card_index": 1,
            "Serial No": "1",
            "Voter ID": "WWB1234567",
            "Name": "ALICE DEVI",
            "relation_type": "Husband",
            "Father Name": "",
            "House No": "1-12",
            "Age": "35",
            "Gender": "Female",
            "status": "OK",
        },
        {
            "pdf": "sample.pdf",
            "page_no": 3,
            "card_index": 2,
            "Serial No": "2",
            "Voter ID": "WWB7654321",
            "Name": "BOB RAO",
            "relation_type": "Father",
            "Father Name": "SUBBA RAO",
            "House No": "02/3",
            "Age": "40",
            "Gender": "Male",
            "status": "OK",
        },
    ]
    pred_active = [
        {
            "_page_no": 3,
            "_card_index": 1,
            "Serial No": "1",
            "Voter ID": "WWB1234567",
            "Name": "ALICE DEVI",
            "Father Name": "",
            "House No": "1-12",
            "Age": "35",
            "Gender": "Female",
        },
        {
            "_page_no": 3,
            "_card_index": 2,
            "Serial No": "2",
            "Voter ID": "WWB7654321",
            "Name": "B0B RAO",  # auto-accepted error
            "Father Name": "SUBBA RAO",
            "House No": "02/3",
            "Age": "40",
            "Gender": "Male",
        },
    ]
    metrics = evaluate_against_ground_truth(gt, pred_active)
    assert metrics["full_row_exact"] == 1
    assert metrics["columns"]["Father Name"]["exact_match_pct"] == 100.0
    assert metrics["columns"]["Name"]["errors"] == 1
    assert metrics["columns"]["Name"]["auto_accepted_errors"] == 1
    assert metrics["columns"]["Name"]["auto_accept_error_rate_pct"] == 50.0
