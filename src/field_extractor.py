"""Field Extractor: Config-driven label-anchored parser supporting multi-line wrapped names."""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.config import load_labels_config
from src.models import GenderEnum, RelationshipEnum


class FieldExtractor:
    """
    Parses voter text blocks using labels loaded from config/labels.json.
    Supports wrapped multi-line names, relation names, and house numbers without guessing.
    """

    def __init__(self, labels_config_path: Optional[Path] = None):
        self.cfg = load_labels_config(labels_config_path)
        self.labels = self.cfg["labels"]
        self.known_genders = self.cfg["known_genders"]
        self._compile_patterns()

    @staticmethod
    def _build_alternation(variants: List[str]) -> str:
        sorted_v = sorted(variants, key=len, reverse=True)
        escaped = [re.escape(v).replace(r"\ ", r"\s*") for v in sorted_v]
        return "(?:" + "|".join(escaped) + ")"

    def _compile_patterns(self):
        rel_variants: List[Tuple[RelationshipEnum, str]] = []
        for key, rel_enum in (
            ("father", RelationshipEnum.FATHER),
            ("husband", RelationshipEnum.HUSBAND),
            ("mother", RelationshipEnum.MOTHER),
            ("other", RelationshipEnum.OTHER),
        ):
            for v in self.labels.get(key, []):
                rel_variants.append((rel_enum, v))

        self._rel_patterns: List[Tuple[RelationshipEnum, re.Pattern]] = []
        # Broad separator set: used ONLY to recognise where a label ends when splitting lines.
        sep_chars = r"[:;\-\.=\#\"'“”‘’!\|\?>¢~+]"
        # Separator consumed in front of a NAME value. It must never swallow '|', '!', '.', 'I' or 'l',
        # because OCR renders a printed initial "I" / "I." as '|' or '!' (e.g. "Name : I.RAMESH" ->
        # "Name :|.RAMESH"). Swallowing them silently deleted surname initials such as "PI.".
        name_sep = r"(?:\s*[:;=>+~¢\-]){0,3}\s*"
        # Numeric/closed-vocabulary fields (house, age, gender) may also see ':' misread as '.'.
        field_sep = r"(?:\s*[:;=>+~¢\-\.]){0,3}\s*"
        self._name_value_sep = name_sep
        for rel_enum, variant in sorted(rel_variants, key=lambda item: len(item[1]), reverse=True):
            pat = re.compile(
                rf"^{re.escape(variant).replace(chr(92) + ' ', chr(92) + 's*')}{name_sep}(.*)$",
                re.IGNORECASE,
            )
            self._rel_patterns.append((rel_enum, pat))

        name_alt = self._build_alternation(self.labels["name"])
        house_alt = self._build_alternation(self.labels["house_no"])
        age_alt = self._build_alternation(self.labels["age"])
        gender_alt = self._build_alternation(self.labels["gender"])
        rel_alt = self._build_alternation([v for _, v in rel_variants])

        # Order longest/compound labels BEFORE "Name" so "Fathers Name:" is never split at "Name:"
        all_labels_ordered = f"(?:{rel_alt}|{house_alt}|{age_alt}|{gender_alt}|{name_alt})"
        self._inline_label_re = re.compile(
            rf"(?<![A-Za-z0-9'])(?:{all_labels_ordered}\s*(?:{sep_chars}|(?=\s+(?:\d|Male|Female|Third)))|(?:{gender_alt})\s+(?:t|2)\s+(?=(?:Male|Female|Third|M[ae][il]|F[eo]m)))",
            re.IGNORECASE,
        )

        self._name_re = re.compile(rf"^{name_alt}{name_sep}(.*)$", re.IGNORECASE)
        self._house_re = re.compile(rf"^{house_alt}{field_sep}(.*)$", re.IGNORECASE)
        self._age_re = re.compile(rf"^{age_alt}{field_sep}(.*)$", re.IGNORECASE)
        self._gender_re = re.compile(rf"^{gender_alt}\s*(?:{sep_chars}+|(?:\bt\b|\b2\b)(?=\s+(?:Male|Female|Third|M[ae][il]|F[eo]m)))?\s*(.*)$", re.IGNORECASE)

        self._gender_map: Dict[str, GenderEnum] = {}
        for canonical, aliases in self.known_genders.items():
            enum_val = GenderEnum(canonical)
            for alias in aliases:
                self._gender_map[alias.strip().lower()] = enum_val

    @staticmethod
    def clean_value(text: str) -> str:
        """Collapse excess internal whitespace and strip stray outer separators only."""
        if not text:
            return ""
        cleaned = re.sub(r"[\t\r\n]+", " ", text)
        cleaned = re.sub(r"^[\s:;\-]+", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned

    @staticmethod
    def clean_house_no(text: str) -> str:
        """Keep slashes, hyphens, leading zeros, and alphanumeric house numbers intact."""
        if not text:
            return ""
        cleaned = re.sub(r"[\t\r\n]+", " ", text)
        cleaned = re.sub(r"^[\s:;\-]+", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned

    def parse_gender(self, raw_gender: str) -> Tuple[Optional[GenderEnum], str]:
        """Match raw printed gender strictly against configured known_genders."""
        printed = self.clean_value(raw_gender)
        if not printed:
            return None, ""
        norm = printed.lower()
        if norm in self._gender_map:
            return self._gender_map[norm], printed
        return None, printed

    def _split_inline_segments(self, line: str) -> List[str]:
        """Split a line cleanly at matched label starts (e.g. 'Age : 35 Gender : Male')."""
        matches = list(self._inline_label_re.finditer(line))
        if len(matches) <= 1:
            return [line]
        segments: List[str] = []
        starts = [m.start() for m in matches]
        if starts[0] > 0:
            prefix = line[:starts[0]].strip()
            if prefix:
                segments.append(prefix)
        for idx, start_pos in enumerate(starts):
            end_pos = starts[idx + 1] if idx + 1 < len(starts) else len(line)
            seg = line[start_pos:end_pos].strip()
            if seg:
                segments.append(seg)
        return segments or [line]

    def parse_text_block(self, text_block: str) -> Dict[str, Any]:
        """
        Parse the card's text block (excluding Serial, EPIC, and Photo box).
        Supports wrapped multi-line values for Name, Relation Name, and House No.
        """
        result: Dict[str, Any] = {
            "name": "",
            "father_name": "",
            "relationship_type": None,
            "relative_name": "",
            "house_no": "",
            "age": None,
            "raw_age_text": "",
            "gender": None,
            "raw_gender_text": "",
            "labels_found": {
                "name": False,
                "relation": False,
                "house_no": False,
                "age": False,
                "gender": False,
            },
        }

        lines = [ln.strip() for ln in (text_block or "").splitlines() if ln.strip()]
        active_field: Optional[str] = None

        for raw_line in lines:
            if raw_line.lower() in ("photo", "available", "not available", "photo available"):
                continue

            segments = self._split_inline_segments(raw_line)
            for seg in segments:
                matched_label = False

                for rel_enum, rel_re in self._rel_patterns:
                    m_rel = rel_re.match(seg)
                    if m_rel and not result["labels_found"]["relation"]:
                        result["labels_found"]["relation"] = True
                        result["relationship_type"] = rel_enum
                        result["relative_name"] = self.clean_value(m_rel.group(1))
                        active_field = "relation"
                        matched_label = True
                        break
                if matched_label:
                    continue

                m_name = self._name_re.match(seg)
                if m_name and not result["labels_found"]["name"]:
                    result["labels_found"]["name"] = True
                    result["name"] = self.clean_value(m_name.group(1))
                    active_field = "name"
                    continue

                m_house = self._house_re.match(seg)
                if m_house and not result["labels_found"]["house_no"]:
                    result["labels_found"]["house_no"] = True
                    result["house_no"] = self.clean_house_no(m_house.group(1))
                    active_field = "house_no"
                    continue

                m_age = self._age_re.match(seg)
                if m_age and not result["labels_found"]["age"]:
                    result["labels_found"]["age"] = True
                    raw_age = self.clean_value(m_age.group(1))
                    result["raw_age_text"] = raw_age
                    if re.fullmatch(r"\d{1,3}", raw_age):
                        result["age"] = int(raw_age)
                    active_field = None
                    continue

                m_gender = self._gender_re.match(seg)
                if m_gender and not result["labels_found"]["gender"]:
                    result["labels_found"]["gender"] = True
                    g_enum, g_printed = self.parse_gender(m_gender.group(1))
                    result["gender"] = g_enum
                    result["raw_gender_text"] = g_printed
                    active_field = None
                    continue

                if active_field == "name":
                    cont = self.clean_value(seg)
                    if cont:
                        result["name"] = f"{result['name']} {cont}".strip()
                elif active_field == "relation":
                    cont = self.clean_value(seg)
                    if cont:
                        result["relative_name"] = f"{result['relative_name']} {cont}".strip()
                elif active_field == "house_no":
                    cont = self.clean_house_no(seg)
                    if cont:
                        result["house_no"] = f"{result['house_no']} {cont}".strip()

        if result["relationship_type"] == RelationshipEnum.FATHER:
            result["father_name"] = result["relative_name"]
        else:
            result["father_name"] = ""

        return result
