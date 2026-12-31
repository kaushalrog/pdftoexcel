"""Security and PII-safe logging controls (Milestone 1)."""

import logging
import re
from typing import Any

# Matches Indian Voter ID / EPIC shapes like WWB1234567, HSW2049013, ABC/1234567
_EPIC_RE = re.compile(r"\b[A-Z]{2,4}/?[0-9]{6,9}\b")
# Matches labelled personal fields in raw OCR or debug text
_LABEL_PII_RE = re.compile(
    r"(\b(?:Name|Voter\s*ID|Father'?s?\s*Name|Fathers\s*Name|Husband'?s?\s*Name|Husbands\s*Name|"
    r"Mother'?s?\s*Name|Mothers\s*Name|House\s*(?:No|Number)|Relative\s*Name)\s*[:=\-]\s*)([^\r\n|,;}]+)",
    re.IGNORECASE,
)
# Matches serialized dict keys carrying PII
_DICT_PII_RE = re.compile(
    r"(['\"](?:name|voter_id|father_name|relative_name|house_no|raw_ocr_text|all_readings)['\"]\s*:\s*)(['\"][^'\"]*['\"])",
    re.IGNORECASE,
)


def redact_pii(text: str) -> str:
    """Scrub Voter IDs, labelled voter names, house numbers, and serialized OCR text from log strings."""
    if not text:
        return text
    scrubbed = _EPIC_RE.sub("[REDACTED_EPIC]", text)
    scrubbed = _LABEL_PII_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _DICT_PII_RE.sub(r"\1'[REDACTED]'", scrubbed)
    return scrubbed


class PIIRedactingFilter(logging.Filter):
    """Logging filter that guarantees no voter PII is written to application log streams."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_pii(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
            elif isinstance(record.msg, str):
                record.msg = redact_pii(record.msg)
        except Exception:
            record.msg = "[LOG_REDACTION_ERROR]"
            record.args = ()
        return True


def configure_secure_logging(level: int = logging.INFO) -> logging.Filter:
    """Attach PIIRedactingFilter to root and uvicorn loggers idempotently."""
    flt = PIIRedactingFilter()
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
    else:
        root.setLevel(min(root.level or level, level))

    for target_name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "electoral_roll"):
        lg = logging.getLogger(target_name) if target_name else root
        if not any(isinstance(existing, PIIRedactingFilter) for existing in lg.filters):
            lg.addFilter(flt)
        for handler in lg.handlers:
            if not any(isinstance(existing, PIIRedactingFilter) for existing in handler.filters):
                handler.addFilter(flt)
    return flt
