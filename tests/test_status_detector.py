"""Unit tests for StatusDetector: badges, DELETED stamps, and supplements without deletion."""

import unittest
import cv2
import numpy as np
from PIL import Image

from src.models import ElectorStatus, GenderEnum, RecordType, RelationshipEnum, VoterRecord
from src.status_detector import StatusDetector


class TestStatusDetector(unittest.TestCase):

    def setUp(self):
        self.detector = StatusDetector()

    def test_deletion_codes_and_hash(self):
        s, h, st, rt, _ = self.detector.detect_serial_and_status("# 547", "VOTER_GRID")
        self.assertEqual(s, 547)
        self.assertTrue(h)
        self.assertEqual(st, ElectorStatus.OK)
        self.assertEqual(rt, RecordType.MOTHER_ROLL)

        s2, h2, st2, rt2, _ = self.detector.detect_serial_and_status("S 1018", "VOTER_GRID")
        self.assertEqual(s2, 1018)
        self.assertEqual(st2, ElectorStatus.DELETED)

    def test_clean_crop_has_no_deleted_stamp(self):
        img = np.full((180, 420, 3), 255, dtype=np.uint8)
        cv2.putText(img, "Name : TEST VOTER", (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 1)
        cv2.putText(img, "House Number : 1-2", (10, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 1)
        detected, _ = self.detector.detect_deleted_stamp(Image.fromarray(img))
        self.assertFalse(detected)

    def test_supplements_apply_corrections_and_deletions_keeping_all_rows_and_logging_originals(self):
        m1 = VoterRecord(
            serial_number=1,
            voter_id="WWB0000001",
            name="OLD NAME",
            relationship_type=RelationshipEnum.FATHER,
            relative_name="OLD FATHER",
            father_name="OLD FATHER",
            house_no="1-1",
            age=30,
            gender=GenderEnum.MALE,
            page_no=3,
            card_index=1,
            card_id="P003_C01",
        )
        m2 = VoterRecord(
            serial_number=2,
            voter_id="WWB0000002",
            name="DEL VOTER",
            relationship_type=RelationshipEnum.FATHER,
            relative_name="FATHER TWO",
            father_name="FATHER TWO",
            house_no="1-2",
            age=40,
            gender=GenderEnum.FEMALE,
            page_no=3,
            card_index=2,
            card_id="P003_C02",
        )
        add1 = VoterRecord(
            serial_number=3,
            voter_id="WWB0000003",
            name="NEW VOTER",
            relationship_type=RelationshipEnum.FATHER,
            relative_name="FATHER THREE",
            father_name="FATHER THREE",
            house_no="1-3",
            age=22,
            gender=GenderEnum.MALE,
            page_no=4,
            card_index=1,
            card_id="P004_C01",
            record_type=RecordType.SUPPLEMENT_ADDITION,
        )
        del2 = VoterRecord(
            serial_number=2,
            voter_id="WWB0000002",
            deletion_reason_code="E",
            deletion_reason_desc="Expired",
            page_no=5,
            card_index=1,
            card_id="P005_C01",
            record_type=RecordType.SUPPLEMENT_DELETION,
        )
        corr1 = VoterRecord(
            serial_number=1,
            name="CORRECTED NAME",
            age=31,
            page_no=6,
            card_index=1,
            card_id="P006_C01",
            record_type=RecordType.SUPPLEMENT_CORRECTION,
        )

        merged, logs = self.detector.apply_supplements([m1, m2], [add1], [del2], [corr1])
        self.assertEqual(len(merged), 3)  # Never delete rows
        self.assertEqual(merged[0].name, "CORRECTED NAME")
        self.assertEqual(merged[0].age, 31)
        self.assertEqual(merged[1].status, ElectorStatus.DELETED)

        corr_logs = [l for l in logs if l.action == "CORRECTION"]
        self.assertEqual(len(corr_logs), 1)
        self.assertEqual(corr_logs[0].original_values["name"], "OLD NAME")
        self.assertEqual(corr_logs[0].new_values["name"], "CORRECTED NAME")


if __name__ == "__main__":
    unittest.main()
