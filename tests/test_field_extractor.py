"""Unit tests for config-driven FieldExtractor, wrapped names, Father Name rule, and House No text."""

import unittest
from src.field_extractor import FieldExtractor
from src.models import GenderEnum, RelationshipEnum


class TestFieldExtractor(unittest.TestCase):

    def setUp(self):
        self.extractor = FieldExtractor()

    def test_father_name_filled_only_for_father_label(self):
        text_father = (
            "Name : MERALA THIRUMALAIAH\n"
            "Fathers Name: LATE MERALA\n"
            "CHENGALRAYAMANDADI\n"
            "House Number : 002-8/A\n"
            "Age : 59 Gender : Male"
        )
        res = self.extractor.parse_text_block(text_father)
        self.assertEqual(res["name"], "MERALA THIRUMALAIAH")
        self.assertEqual(res["relationship_type"], RelationshipEnum.FATHER)
        self.assertEqual(res["relative_name"], "LATE MERALA CHENGALRAYAMANDADI")
        self.assertEqual(res["father_name"], "LATE MERALA CHENGALRAYAMANDADI")
        self.assertEqual(res["house_no"], "002-8/A")
        self.assertEqual(res["age"], 59)
        self.assertEqual(res["gender"], GenderEnum.MALE)

    def test_husband_mother_other_leave_father_name_blank(self):
        for label, expected_rel in [
            ("Husbands Name: PAPAAIAH", RelationshipEnum.HUSBAND),
            ("Mothers Name: S CHINNAPAPA", RelationshipEnum.MOTHER),
            ("Others: P CHINNAYYA", RelationshipEnum.OTHER),
        ]:
            txt = f"Name : TEST VOTER\n{label}\nHouse Number : 1-3\nAge : 33 Gender : Female"
            res = self.extractor.parse_text_block(txt)
            self.assertEqual(res["relationship_type"], expected_rel)
            self.assertNotEqual(res["relative_name"], "")
            self.assertEqual(res["father_name"], "")

    def test_wrapped_voter_name_and_wrapped_father_name(self):
        txt = (
            "Name : JAGANNADHA NAIDU\n"
            "NALLAPOTHU\n"
            "Fathers Name: CHENGALRAYA NAIDU\n"
            "NALLAPOTHU\n"
            "House Number : BLOCK04\n"
            "Age : 63 Gender : Male"
        )
        res = self.extractor.parse_text_block(txt)
        self.assertEqual(res["name"], "JAGANNADHA NAIDU NALLAPOTHU")
        self.assertEqual(res["father_name"], "CHENGALRAYA NAIDU NALLAPOTHU")
        self.assertEqual(res["relative_name"], "CHENGALRAYA NAIDU NALLAPOTHU")
        self.assertEqual(res["house_no"], "BLOCK04")

    def test_third_gender_and_unknown_gender(self):
        txt_tg = "Name : A B\nFathers Name: C D\nHouse Number : 1/2\nAge : 25 Gender : Third Gender"
        res_tg = self.extractor.parse_text_block(txt_tg)
        self.assertEqual(res_tg["gender"], GenderEnum.THIRD_GENDER)
        self.assertEqual(res_tg["raw_gender_text"], "Third Gender")

        txt_bad = "Name : A B\nFathers Name: C D\nHouse Number : 1/2\nAge : 25 Gender : UnknownX"
        res_bad = self.extractor.parse_text_block(txt_bad)
        self.assertIsNone(res_bad["gender"])
        self.assertEqual(res_bad["raw_gender_text"], "UnknownX")


if __name__ == "__main__":
    unittest.main()
