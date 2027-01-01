"""Unit tests for VoterIDValidator (strict validation, zero look-alike auto-correction)."""

import unittest
from src.voter_id_validator import VoterIDValidator


class TestVoterIDValidator(unittest.TestCase):

    def setUp(self):
        self.validator = VoterIDValidator()

    def test_valid_standard_epic(self):
        ok, preserved, reason = self.validator.validate_epic("ABC1234567")
        self.assertTrue(ok)
        self.assertEqual(preserved, "ABC1234567")
        self.assertEqual(reason, "")

    def test_no_autocorrection_for_lookalikes(self):
        # Must NOT convert leading '0' to 'O' or trailing 'O' to '0'
        ok1, p1, r1 = self.validator.validate_epic("0WB1222660")
        self.assertFalse(ok1)
        self.assertEqual(p1, "0WB1222660")
        self.assertIn("not 3 letters + 7 digits", r1)

        ok2, p2, r2 = self.validator.validate_epic("WWB122O66O")
        self.assertFalse(ok2)
        self.assertEqual(p2, "WWB122O66O")
        self.assertIn("not 3 letters + 7 digits", r2)

    def test_legacy_epic_preserved_and_flagged(self):
        ok, preserved, reason = self.validator.validate_epic("AP/07/054/012345")
        self.assertFalse(ok)
        self.assertEqual(preserved, "AP/07/054/012345")
        self.assertIn("legacy", reason.lower())


if __name__ == "__main__":
    unittest.main()
