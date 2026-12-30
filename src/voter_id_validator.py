"""Voter ID (EPIC) Validator: Strict format validation with ZERO character auto-correction."""

import re
from typing import Tuple


class VoterIDValidator:
    """
    Validates ECI EPIC Voter ID format without modifying or guessing look-alike characters.
    Standard format is 3 uppercase letters followed by 7 digits (e.g. WWB1222660).
    Older formats (e.g. AP/07/054/012345) are flagged for review and left unchanged.
    """

    STANDARD_EPIC_REGEX = re.compile(r"^[A-Z]{3}[0-9]{7}$")
    LEGACY_EPIC_REGEX = re.compile(r"^[A-Z]{2,3}/[0-9]{2,4}/[0-9]{2,4}/[0-9]{4,7}$")

    def validate_epic(self, epic_id: str) -> Tuple[bool, str, str]:
        """
        Validate EPIC string without altering any characters (only strips surrounding whitespace).
        Returns: (is_standard_valid, preserved_epic, reason_if_flagged)
        """
        cleaned = (epic_id or "").strip()
        if not cleaned:
            return False, "", "Voter ID is empty"

        if self.STANDARD_EPIC_REGEX.match(cleaned):
            return True, cleaned, ""

        if self.LEGACY_EPIC_REGEX.match(cleaned):
            return False, cleaned, f"Non-standard/legacy EPIC format '{cleaned}'"

        return False, cleaned, f"EPIC '{cleaned}' is not 3 letters + 7 digits"
