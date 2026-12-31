"""Lifecycle Reconciler: Strict checks producing VERIFIED, NOT VERIFIED, or UNCONFIRMED (Milestone 5)."""

from collections import Counter
from typing import Any, Dict, List, Optional


class LifecycleReconciler:
    """
    Reconciles extracted voter lifecycle against PDF cover/summary counts and section serial rules:
    - Marks UNCONFIRMED if no expected cover/summary counts were found on the PDF.
    - Marks NOT VERIFIED if ANY page, card closure, section serial, duplicate Voter ID,
      summary/gender total, or unresolved field status (NEEDS_REVIEW/MISSING/INVALID) fails.
    - Marks VERIFIED ONLY when every check passes and zero fields remain NEEDS_REVIEW/MISSING/INVALID.
    """

    def reconcile(
        self,
        all_records: List[Dict[str, Any]],
        current_voters: List[Dict[str, Any]],
        deleted_voters: List[Dict[str, Any]],
        cards_detected_total: int,
        summary_expected: Optional[Dict[str, int]] = None,
        page_anomalies: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        page_anomalies = page_anomalies or {}
        checks: List[Dict[str, Any]] = []
        failed_reasons: List[str] = []
        involved_pages = set()

        # 1. Duplicate Voter IDs among CURRENT voters ONLY
        epic_counts = Counter(
            (r.get("voter_id") or "").strip().upper()
            for r in current_voters
            if (r.get("voter_id") or "").strip()
        )
        dup_epics = {e: c for e, c in epic_counts.items() if c > 1}
        dup_epic_ok = len(dup_epics) == 0
        if not dup_epic_ok:
            for r in current_voters:
                if (r.get("voter_id") or "").strip().upper() in dup_epics:
                    involved_pages.add(int(r.get("page_no") or 0))
            failed_reasons.append(f"Duplicate Voter IDs among current voters: {list(dup_epics.keys())}")
        checks.append({
            "check": "Current Voter Unique EPICs",
            "expected": "0 duplicates",
            "actual": f"{len(dup_epics)} duplicate(s)",
            "passed": dup_epic_ok,
        })

        # 2. Section-scoped Serial sequence check (gaps & repeats within each section)
        by_section: Dict[str, List[Dict[str, Any]]] = {}
        for r in all_records:
            sec = (r.get("section_name") or "DEFAULT").strip() or "DEFAULT"
            by_section.setdefault(sec, []).append(r)

        sec_gaps: Dict[str, List[int]] = {}
        sec_dups: Dict[str, List[int]] = {}
        for sec, items in by_section.items():
            nums = [int(x["serial_no"]) for x in items if str(x.get("serial_no", "")).isdigit()]
            if not nums:
                continue
            cnts = Counter(nums)
            dups = sorted(k for k, c in cnts.items() if c > 1)
            if dups:
                sec_dups[sec] = dups
                for x in items:
                    if str(x.get("serial_no", "")).isdigit() and int(x["serial_no"]) in dups:
                        involved_pages.add(int(x.get("page_no") or 0))
            lo, hi = min(nums), max(nums)
            if hi - lo <= len(nums) + 50:
                missing = [v for v in range(lo, hi + 1) if v not in cnts]
                if missing:
                    sec_gaps[sec] = missing
        serial_ok = (len(sec_gaps) == 0 and len(sec_dups) == 0)
        if not serial_ok:
            failed_reasons.append(f"Section serial anomalies (gaps={sec_gaps}, repeats={sec_dups})")
        checks.append({
            "check": "Section Serial Continuity",
            "expected": "No gaps or repeats per section",
            "actual": "PASS" if serial_ok else f"gaps={sec_gaps}, dups={sec_dups}",
            "passed": serial_ok,
        })

        # 3. Card closure check (cards detected vs current + deleted, accounting for in-place deletion matches)
        # Note: if a deletion supplement matched an existing main-roll record, records count == main + added (+ standalone del)
        written_plus_deleted = len(current_voters) + len(deleted_voters)
        closure_ok = (written_plus_deleted == cards_detected_total) or (len(all_records) == cards_detected_total)
        if not closure_ok:
            failed_reasons.append(f"Card closure mismatch: current({len(current_voters)}) + deleted({len(deleted_voters)}) vs detected({cards_detected_total})")
        checks.append({
            "check": "Cards Detected vs Exported Closure",
            "expected": str(cards_detected_total),
            "actual": f"{len(current_voters)} current + {len(deleted_voters)} deleted",
            "passed": closure_ok,
        })

        # 4. Page audit checks
        bad_pages = sorted(
            set(page_anomalies.get("unknown_pages", []))
            | set(page_anomalies.get("blank_pages", []))
            | set(page_anomalies.get("damaged_pages", []))
            | set(page_anomalies.get("out_of_order_pages", []))
            | set(page_anomalies.get("missing_printed_pages", []))
        )
        pages_ok = len(bad_pages) == 0 and not page_anomalies.get("duplicate_pages")
        if not pages_ok:
            involved_pages.update(bad_pages)
            failed_reasons.append(f"Page audit anomalies: bad_pages={bad_pages}, duplicates={page_anomalies.get('duplicate_pages')}")
        checks.append({
            "check": "Page Sequence & Integrity",
            "expected": "All pages clean",
            "actual": "PASS" if pages_ok else f"issues on {bad_pages}",
            "passed": pages_ok,
        })

        # 5. Zero unresolved cells (NEEDS_REVIEW, MISSING, INVALID) check across current voters
        unresolved_cells = []
        for r in current_voters:
            fstat = r.get("field_statuses") or {}
            for col, st in fstat.items():
                if st in ("NEEDS_REVIEW", "MISSING", "INVALID"):
                    unresolved_cells.append((r.get("page_no"), r.get("card_index"), col, st))
                    involved_pages.add(int(r.get("page_no") or 0))
        all_fields_resolved = len(unresolved_cells) == 0
        if not all_fields_resolved:
            failed_reasons.append(f"{len(unresolved_cells)} cell(s) still NEEDS_REVIEW/MISSING/INVALID")
        checks.append({
            "check": "All Current Voter Cells Confirmed",
            "expected": "0 unresolved cells",
            "actual": f"{len(unresolved_cells)} unresolved",
            "passed": all_fields_resolved,
        })

        # 6. Summary / Cover expected counts reconciliation (including gender)
        ext_male = sum(1 for r in current_voters if r.get("gender") == "Male")
        ext_female = sum(1 for r in current_voters if r.get("gender") == "Female")
        ext_third = sum(1 for r in current_voters if r.get("gender") == "Third Gender")
        ext_net = len(current_voters)

        summary_confirmed = False
        has_summary_expected = bool(summary_expected and any(summary_expected.get(k) is not None for k in ("net_total", "mother_total", "net_male", "net_female")))
        if not has_summary_expected:
            checks.append({
                "check": "Summary & Cover Counts Match",
                "expected": "Missing summary/cover counts",
                "actual": f"Net={ext_net} (M={ext_male}, F={ext_female}, TG={ext_third})",
                "passed": False,
            })
        else:
            mismatches = []
            for key, actual_v in (
                ("net_total", ext_net),
                ("net_male", ext_male),
                ("net_female", ext_female),
                ("net_third", ext_third),
                ("deletions_total", len(deleted_voters)),
            ):
                exp_v = summary_expected.get(key)
                if exp_v is not None and int(exp_v) != int(actual_v):
                    mismatches.append(f"{key}: exp={exp_v} vs got={actual_v}")
            summary_confirmed = len(mismatches) == 0
            if not summary_confirmed:
                failed_reasons.append("Summary count mismatch: " + "; ".join(mismatches))
            checks.append({
                "check": "Summary & Cover Counts Match",
                "expected": str({k: v for k, v in summary_expected.items() if v is not None}),
                "actual": f"Net={ext_net} (M={ext_male}, F={ext_female}, TG={ext_third}), Del={len(deleted_voters)}",
                "passed": summary_confirmed,
            })

        if not has_summary_expected and dup_epic_ok and serial_ok and closure_ok and pages_ok and all_fields_resolved:
            verdict = "UNCONFIRMED"
        elif has_summary_expected and summary_confirmed and dup_epic_ok and serial_ok and closure_ok and pages_ok and all_fields_resolved:
            verdict = "VERIFIED"
        else:
            verdict = "NOT VERIFIED" if failed_reasons else "UNCONFIRMED"

        return {
            "verdict": verdict,
            "checks": checks,
            "failed_reasons": failed_reasons,
            "pages_involved": sorted(p for p in involved_pages if p > 0),
            "unresolved_count": len(unresolved_cells),
            "duplicate_epics": dup_epics,
            "section_serial_gaps": sec_gaps,
            "section_serial_duplicates": sec_dups,
            "extracted_totals": {
                "current_voters": ext_net,
                "deleted_voters": len(deleted_voters),
                "net_male": ext_male,
                "net_female": ext_female,
                "net_third_gender": ext_third,
            },
        }
