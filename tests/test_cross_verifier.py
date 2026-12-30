"""Unit tests for CrossVerifier validation rules and reconciliation."""

import unittest
from src.cross_verifier import CrossVerifier
from src.models import (
    ElectorStatus,
    GenderEnum,
    PageClassificationLog,
    PageType,
    RecordType,
    RelationshipEnum,
    SummaryCounts,
    VoterRecord,
)


class TestCrossVerifier(unittest.TestCase):

    def setUp(self):
        self.verifier = CrossVerifier()

    def test_validation_flags_all_required_rules(self):
        r_ok = VoterRecord(
            serial_number=1,
            voter_id="WWB1222660",
            name="VENKATESH G",
            father_name="GOPAL G",
            relationship_type=RelationshipEnum.FATHER,
            relative_name="GOPAL G",
            house_no="01-23/A",
            age=34,
            gender=GenderEnum.MALE,
            raw_gender_text="Male",
            ocr_confidence=92.0,
            labels_found={"name": True, "relation": True, "house_no": True, "age": True, "gender": True},
            page_no=3,
            card_index=1,
            card_id="C1",
        )
        r_bad = VoterRecord(
            serial_number=3,  # sequence break (skipped 2)
            voter_id="0WB1222660",  # invalid format (leading zero)
            name="RAMU 123",  # digits in name
            relationship_type=RelationshipEnum.HUSBAND,
            relative_name="SITA|",  # stray symbol
            house_no="1-2",
            age=15,  # < 18
            gender=None,
            raw_gender_text="InvalidG",
            ocr_confidence=50.0,
            serial_mismatch=True,
            page_no=3,
            card_index=2,
            card_id="C2",
        )
        self.verifier.validate_and_flag_records([r_ok, r_bad])
        self.assertEqual(r_ok.status, ElectorStatus.OK)
        self.assertEqual(r_ok.review_reason_text, "")

        self.assertEqual(r_bad.status, ElectorStatus.REVIEW)
        reason = r_bad.review_reason_text
        self.assertIn("not 3 letters + 7 digits", reason)
        self.assertIn("Age out of range", reason)
        self.assertIn("Unknown Gender", reason)
        self.assertIn("Serial sequence break", reason)
        self.assertIn("Name contains digits", reason)
        self.assertIn("stray symbol", reason)
        self.assertIn("Low OCR confidence", reason)
        self.assertIn("Enlarged crop OCR mismatch on Serial No", reason)

    def test_reconciliation_verified_and_not_verified(self):
        recs = [
            VoterRecord(
                serial_number=1, voter_id="WWB0000001", name="A", father_name="FA",
                relationship_type=RelationshipEnum.FATHER, relative_name="FA",
                house_no="1-1", age=25, gender=GenderEnum.MALE, raw_gender_text="Male",
                ocr_confidence=90.0, page_no=3, card_index=1, card_id="C1", record_type=RecordType.MOTHER_ROLL,
            ),
            VoterRecord(
                serial_number=2, voter_id="WWB0000002", name="B",
                relationship_type=RelationshipEnum.HUSBAND, relative_name="HB",
                house_no="1-2", age=30, gender=GenderEnum.FEMALE, raw_gender_text="Female",
                status=ElectorStatus.DELETED,
                ocr_confidence=90.0, page_no=3, card_index=2, card_id="C2", record_type=RecordType.MOTHER_ROLL,
            ),
            VoterRecord(
                serial_number=3, voter_id="WWB0000003", name="C", father_name="FC",
                relationship_type=RelationshipEnum.FATHER, relative_name="FC",
                house_no="1-3", age=22, gender=GenderEnum.THIRD_GENDER, raw_gender_text="Third Gender",
                ocr_confidence=90.0, page_no=4, card_index=1, card_id="C3", record_type=RecordType.SUPPLEMENT_ADDITION,
            ),
        ]
        summary = SummaryCounts(
            mother_male=1, mother_female=1, mother_third=0, mother_total=2,
            additions_male=0, additions_female=0, additions_third=1, additions_total=1,
            deletions_male=0, deletions_female=1, deletions_third=0, deletions_total=1,
            gender_diff_total=0,
            net_male=1, net_female=0, net_third=1, net_total=2,
        )
        plogs = [
            PageClassificationLog(page_no=3, page_type=PageType.VOTER_GRID, card_count=2),
            PageClassificationLog(page_no=4, page_type=PageType.ADDITIONS, card_count=1),
            PageClassificationLog(page_no=5, page_type=PageType.SUMMARY, card_count=0),
        ]
        rep_ok = self.verifier.reconcile(recs, {3: 2, 4: 1}, 3, plogs, summary)
        self.assertEqual(rep_ok.verification_status, "VERIFIED")
        self.assertTrue(rep_ok.is_valid)

        # Break page closure on page 3 (detected 3, written 2) -> NOT VERIFIED & lists page 3
        rep_fail = self.verifier.reconcile(recs, {3: 3, 4: 1}, 4, plogs, summary)
        self.assertEqual(rep_fail.verification_status, "NOT VERIFIED")
        self.assertIn(3, rep_fail.pages_involved)


if __name__ == "__main__":
    unittest.main()
