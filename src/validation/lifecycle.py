"""Voter Lifecycle Engine: Strict ordered processing of Main Roll -> Additions -> Deletions -> Corrections (Milestone 5)."""

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

VOTER_COLUMNS = ("Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender")
STANDARD_EPIC_RE = re.compile(r"^[A-Z]{3}[0-9]{7}$")


def field_passes_rule(field_name: str, value: Any, allow_not_applicable: bool = False) -> Tuple[bool, str]:
    s = "" if value is None else str(value).strip()
    if s == "":
        return (True, "") if allow_not_applicable else (False, "MISSING")

    if field_name == "Serial No":
        if s.isdigit() and int(s) >= 1:
            return True, ""
        return False, f"Invalid Serial No: {s!r}"

    if field_name == "Voter ID":
        if STANDARD_EPIC_RE.fullmatch(s):
            return True, ""
        return False, f"Non-standard Voter ID: {s!r}"

    if field_name in ("Name", "Father Name"):
        if len(s) >= 2 and not any(ch.isdigit() or ch in "!@#$%^*()[]{}=\\|;" for ch in s):
            return True, ""
        return False, f"{field_name} contains digits or stray symbols"

    if field_name == "House No":
        return (True, "") if len(s) >= 1 else (False, "Empty House No")

    if field_name == "Age":
        if s.isdigit() and 18 <= int(s) <= 120:
            return True, ""
        return False, f"Age outside 18..120: {s!r}"

    if field_name == "Gender":
        if s in ("Male", "Female", "Third Gender"):
            return True, ""
        return False, f"Invalid printed Gender: {s!r}"

    return True, ""


class VoterLifecycleEngine:
    """
    Maintains explicit voter state ('active', 'added', 'corrected', 'deleted') and change_history
    with source pages. Matches supplement records ONLY via Voter ID or (section + serial_no) —
    never merges on name similarity alone.
    """

    @staticmethod
    def _match_record(
        pool: List[Dict[str, Any]],
        voter_id: str,
        serial_no: str,
        section_name: str = "",
    ) -> Optional[Dict[str, Any]]:
        epic = (voter_id or "").strip().upper()
        ser = (serial_no or "").strip()
        sec = (section_name or "").strip().lower()

        if epic:
            for item in pool:
                if item.get("lifecycle_state") == "deleted":
                    continue
                if (item.get("voter_id") or "").strip().upper() == epic:
                    return item

        if ser:
            if sec:
                for item in pool:
                    if item.get("lifecycle_state") == "deleted":
                        continue
                    if str(item.get("serial_no") or "").strip() == ser and (item.get("section_name") or "").strip().lower() == sec:
                        return item
            for item in pool:
                if item.get("lifecycle_state") == "deleted":
                    continue
                if str(item.get("serial_no") or "").strip() == ser:
                    return item
        return None

    def process(
        self,
        main_cards: List[Dict[str, Any]],
        additions_cards: Optional[List[Dict[str, Any]]] = None,
        deletions_cards: Optional[List[Dict[str, Any]]] = None,
        corrections_cards: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        additions_cards = additions_cards or []
        deletions_cards = deletions_cards or []
        corrections_cards = corrections_cards or []

        records: List[Dict[str, Any]] = []
        correction_logs: List[Dict[str, Any]] = []

        def _make_entry(src: Dict[str, Any], state: str, note: str) -> Dict[str, Any]:
            rec = copy.deepcopy(src)
            rel_type = rec.get("relation_type", "Father")
            f_statuses = dict(rec.get("field_statuses") or {})
            # Compute default field statuses when not explicitly set
            val_map = {
                "Serial No": rec.get("serial_no", ""),
                "Voter ID": rec.get("voter_id", ""),
                "Name": rec.get("name", ""),
                "Father Name": rec.get("father_name", ""),
                "House No": rec.get("house_no", ""),
                "Age": rec.get("age", ""),
                "Gender": rec.get("gender", ""),
            }
            for col in VOTER_COLUMNS:
                if col == "Father Name" and rel_type != "Father":
                    rec["father_name"] = ""
                    f_statuses[col] = "NOT_APPLICABLE"
                    continue
                if col in f_statuses:
                    continue
                v = val_map[col]
                if v is None or str(v).strip() == "":
                    f_statuses[col] = "MISSING"
                elif field_passes_rule(col, v)[0]:
                    f_statuses[col] = "AUTO_ACCEPTED"
                else:
                    f_statuses[col] = "INVALID"

            rec["field_statuses"] = f_statuses
            rec.setdefault("field_evidence", {})
            rec["lifecycle_state"] = state
            rec["overall_status"] = (
                "DELETED" if state == "deleted"
                else ("NEEDS_REVIEW" if any(st in ("NEEDS_REVIEW", "MISSING", "INVALID") for st in f_statuses.values()) else "AUTO_ACCEPTED")
            )
            rec["change_history"] = [{
                "event": state.upper(),
                "source_page": rec.get("page_no"),
                "card_index": rec.get("card_index"),
                "note": note,
            }]
            rec.setdefault("voter_uid", f"V_{rec.get('card_id') or len(records)+1}")
            return rec

        # Step 1: Main roll
        for c in main_cards:
            is_del = bool(c.get("stamp_deleted") or c.get("deletion_code"))
            state = "deleted" if is_del else "active"
            note = f"Main roll card (stamp/badge deletion={c.get('deletion_code') or 'STAMP'})" if is_del else "Main roll card"
            records.append(_make_entry(c, state, note))

        # Step 2: Additions (either separate active voter or marking deleted if stamped)
        for c in additions_cards:
            is_del = bool(c.get("stamp_deleted") or c.get("deletion_code"))
            state = "deleted" if is_del else "added"
            records.append(_make_entry(c, state, "Additions supplement"))

        # Step 3: Deletions supplement (match ONLY by Voter ID or section+serial_no)
        for d in deletions_cards:
            target = self._match_record(records, d.get("voter_id", ""), str(d.get("serial_no") or ""), d.get("section_name", ""))
            if target is not None:
                target["lifecycle_state"] = "deleted"
                target["overall_status"] = "DELETED"
                target["deletion_code"] = d.get("deletion_code") or target.get("deletion_code") or "DELETION_LIST"
                target["change_history"].append({
                    "event": "DELETED_BY_SUPPLEMENT",
                    "source_page": d.get("page_no"),
                    "card_index": d.get("card_index"),
                    "note": f"Matched by Voter ID/Serial in Deletions list",
                })
            else:
                records.append(_make_entry(d, "deleted", "Standalone Deletions supplement entry"))

        # Step 4: Corrections supplement (match ONLY by Voter ID or section+serial_no; preserve originals)
        for corr in corrections_cards:
            target = self._match_record(records, corr.get("voter_id", ""), str(corr.get("serial_no") or ""), corr.get("section_name", ""))
            if target is None:
                correction_logs.append({
                    "status": "UNMATCHED",
                    "source_page": corr.get("page_no"),
                    "card_index": corr.get("card_index"),
                    "serial_no": corr.get("serial_no", ""),
                    "voter_id": corr.get("voter_id", ""),
                    "field": "ALL",
                    "before": "",
                    "after": "",
                    "note": "Correction supplement entry had no matching Voter ID or section/serial",
                })
                continue

            changes_applied = []
            field_pairs = [
                ("voter_id", "Voter ID"),
                ("name", "Name"),
                ("house_no", "House No"),
                ("age", "Age"),
                ("gender", "Gender"),
            ]
            # Father Name correction applies only if card/correction relation is Father
            corr_rel = corr.get("relation_type") or target.get("relation_type", "Father")
            if corr_rel == "Father":
                field_pairs.append(("father_name", "Father Name"))

            for attr, col_name in field_pairs:
                new_val = corr.get(attr)
                if new_val is not None and str(new_val).strip() != "" and str(new_val) != str(target.get(attr) or ""):
                    before_val = str(target.get(attr) or "")
                    target[attr] = new_val
                    target["field_statuses"][col_name] = "AUTO_ACCEPTED" if field_passes_rule(col_name, new_val)[0] else "INVALID"
                    changes_applied.append(f"{col_name}: {before_val!r} -> {new_val!r}")
                    correction_logs.append({
                        "status": "APPLIED",
                        "source_page": corr.get("page_no"),
                        "card_index": corr.get("card_index"),
                        "serial_no": target.get("serial_no", ""),
                        "voter_id": target.get("voter_id", ""),
                        "field": col_name,
                        "before": before_val,
                        "after": str(new_val),
                        "note": "Applied from Corrections supplement",
                    })

            target["lifecycle_state"] = "corrected"
            target["overall_status"] = (
                "NEEDS_REVIEW" if any(st in ("NEEDS_REVIEW", "MISSING", "INVALID") for st in target["field_statuses"].values()) else "AUTO_ACCEPTED"
            )
            target["change_history"].append({
                "event": "CORRECTED",
                "source_page": corr.get("page_no"),
                "card_index": corr.get("card_index"),
                "note": "; ".join(changes_applied) if changes_applied else "Confirmed unchanged by Corrections list",
            })

        current_voters = sorted(
            [r for r in records if r["lifecycle_state"] != "deleted"],
            key=lambda x: (int(x["serial_no"]) if str(x.get("serial_no", "")).isdigit() else 9999999, int(x.get("page_no") or 0), int(x.get("card_index") or 0)),
        )
        deleted_voters = [r for r in records if r["lifecycle_state"] == "deleted"]
        return {
            "all_records": records,
            "current_voters": current_voters,
            "deleted_voters": deleted_voters,
            "correction_logs": correction_logs,
        }
