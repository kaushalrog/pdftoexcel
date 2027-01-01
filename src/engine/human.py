"""Human fix for the cells the engine and the agent could not confirm.

A person types the value they see on the card. The edit is recorded as human-edited (old value, new value,
time), reconciliation runs again and the SAME workbook is rewritten and re-verified. A human edit always wins
over OCR reads and is never touched by the agent. The verdict becomes VERIFIED only when no yellow cell is left
and every count check passes.
"""

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.engine import card_reader as CR
from src.engine.reconcile import COLUMNS, reconcile

_LOCK = threading.Lock()
REL_PREFIX = re.compile(r"^\s*(Husband|Mother|Other)\s*:\s*(.+?)\s*$", re.IGNORECASE)


class EditError(ValueError):
    pass


def validate(card: Dict[str, Any], column: str, value: str) -> Tuple[str, Dict[str, Any]]:
    """
    Check one typed value against the column's rules. Returns (value as written to the workbook, changes to
    apply to the card). Raises EditError with a message a person can act on.
    """
    if column not in COLUMNS:
        raise EditError(f"Unknown column {column!r}")
    v = CR.O.norm_spaces(str(value or ""))
    if not v:
        raise EditError(f"{column} cannot be blank: type what the card shows")
    rel_type = card.get("relation_type", "")
    if column == "Serial No":
        if not CR.is_valid("serial", v):
            raise EditError("Serial No must be a number")
        return v, {"cell": ("serial", v)}
    if column == "Voter ID":
        v = v.replace(" ", "").upper()
        if not CR.is_valid("epic", v):
            raise EditError("Voter ID must look like ABC1234567 (3 letters + 7 digits) or the old AB/12/123/123456 form")
        return v, {"cell": ("epic", v)}
    if column == "Name":
        if not CR.is_valid("name", v):
            raise EditError("Name may contain letters, spaces, dots, apostrophes and hyphens only")
        return v, {"cell": ("name", v)}
    if column == "Father Name":
        if rel_type and rel_type != "Father":
            raise EditError(f"This card's relation is {rel_type}: edit Other Relation instead")
        if not CR.is_valid("rel", v):
            raise EditError("Father Name may contain letters, spaces, dots, apostrophes and hyphens only")
        return v, {"cell": ("rel", v), "relation_type": "Father"}
    if column == "Other Relation":
        m = REL_PREFIX.match(v)
        if not m:
            raise EditError("Other Relation must look like 'Husband: NAME', 'Mother: NAME' or 'Other: NAME'")
        rel, name = m.group(1).capitalize(), m.group(2)
        if rel_type == "Father":
            raise EditError("This card's relation is Father: edit Father Name instead")
        if not CR.is_valid("rel", name):
            raise EditError("The relative's name may contain letters, spaces, dots, apostrophes and hyphens only")
        return f"{rel}: {name}", {"cell": ("rel", name), "relation_type": rel}
    if column == "House No":
        if not CR.is_valid("house", v):
            raise EditError("House No may contain letters, digits and / - . , ( ) only")
        return v, {"cell": ("house", v)}
    if column == "Age":
        if not CR.is_valid("age", v):
            raise EditError("Age must be a whole number from 18 to 120")
        return v, {"cell": ("age", v)}
    if column == "Gender":
        g = CR.GENDERS.get(v.lower())
        if not g:
            raise EditError("Gender must be Male, Female or Third Gender")
        return g, {"cell": ("gender", g)}
    if column == "Status":
        s = v.capitalize()
        if s not in ("Active", "Deleted"):
            raise EditError("Status must be Active or Deleted")
        return s, {"status": s}
    raise EditError(f"{column} cannot be edited")


def apply_edit_to_card(card: Dict[str, Any], column: str, value: str, who: str = "web") -> Dict[str, Any]:
    shown, change = validate(card, column, value)
    old = card["values"].get(column, "")
    if "relation_type" in change:
        card["relation_type"] = change["relation_type"]
    if "cell" in change:
        key, v = change["cell"]
        card["cells"][key].update(value=v, resolved=True, reason="", how="human edit")
    if "status" in change:
        card["values"]["Status"] = change["status"]
        card.get("unresolved", {}).pop("Status", None)
    entry = {"value": shown, "old_value": old, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by": who}
    card.setdefault("human_edits", {})[column] = entry
    CR.derive_row(card)
    card["unreadable"] = not any(card["cells"][k]["value"] for k in ("serial", "epic", "name"))
    return {"page": card["page"], "card_index": card["card_index"], "serial": card["values"]["Serial No"],
            "column": column, **entry}


def _summary_of(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return next((p.get("summary") for p in sorted(log.get("pages", []), key=lambda p: -p.get("page", 0)) if p.get("summary")), None)


def apply_edits(out_dir: Any, edits: List[Dict[str, Any]], who: str = "web") -> Dict[str, Any]:
    """
    Apply human edits [{page, card, column, value}] to a finished run in `out_dir`, re-run reconciliation and
    rewrite + re-verify the same workbook. All edits are validated first; if one is invalid nothing changes.
    """
    from src.engine.agent import deleted_readded_suggestions
    from src.engine.run import agent_summary, export_workbook

    out = Path(out_dir)
    with _LOCK:
        log_path = out / "run_log.json"
        log = json.loads(log_path.read_text(encoding="utf-8"))
        cards = log["cards"]
        by_pos = {(c["page"], c["card_index"]): c for c in cards}
        errors = []
        for e in edits:
            card = by_pos.get((int(e["page"]), int(e["card"])))
            if card is None:
                errors.append({**e, "error": "card not found"})
                continue
            try:
                validate(card, e["column"], e["value"])
            except EditError as err:
                errors.append({**e, "error": str(err)})
        if errors:
            return {"ok": False, "errors": errors}
        applied = [apply_edit_to_card(by_pos[(int(e["page"]), int(e["card"]))], e["column"], e["value"], who) for e in edits]

        cover, summary = log.get("cover"), _summary_of(log)
        rec = reconcile(cards, cover, summary)
        history = log.get("human_edit_log", []) + applied
        meta = {"pdf_name": log.get("pdf", ""), "agent": log.get("agent") or agent_summary(log.get("agent_log", {}), cards),
                "suggestions": deleted_readded_suggestions(cards), "human_edits": history}
        if meta["agent"]:
            meta["agent"] = {**meta["agent"], "still_yellow": sum(len(c["unresolved"]) for c in cards)}
        written, reopen, rewrites = export_workbook(Path(log["output_file"]), cards, rec, cover, summary, meta)
        counts = rec["counts"]
        log.update({
            "verdict": rec["verdict"], "checks": rec["checks"], "unresolved": written["unresolved"],
            "yellow_cells": len(written["unresolved"]), "reopen_check": reopen, "human_edit_log": history,
            "rows": counts["rows"], "active": counts["active"], "deleted": counts["deleted"],
            "active_male": counts["active_male"], "active_female": counts["active_female"],
            "active_third": counts["active_third"], "missing_serials": rec["missing_serials"],
            "repeated_serials": rec["repeated_serials"], "duplicate_epics_active": rec["dup_epics"],
            "blank_father_on_father_cards": sum(1 for c in cards if c["relation_type"] == "Father" and not c["values"]["Father Name"]),
        })
        log_path.write_text(json.dumps(log, indent=1, default=str), encoding="utf-8")
        return {"ok": True, "applied": applied, "verdict": rec["verdict"], "yellow_cells": len(written["unresolved"]),
                "checks": rec["checks"], "reopen_ok": reopen["ok"], "rewrites": rewrites, "log": log}
