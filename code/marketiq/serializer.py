"""Canonical CSV and JSON serializer matching the official output contract."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .models import CasePlan

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def dumps_compact(obj: list[dict[str, Any]]) -> str:
    """Serialize a JSON array as compact single-line UTF-8 JSON."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_output_csv(plans: list[CasePlan], output_path: Path) -> None:
    """Write plans to output.csv with UTF-8 encoding and LF line endings."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for plan in plans:
            writer.writerow(
                {
                    "case_id": plan.case_id,
                    "allocations_json": dumps_compact(plan.allocations_json),
                    "unallocated_budget_usd": plan.unallocated_budget_usd,
                    "decision_metrics_json": dumps_compact(plan.decision_metrics_json),
                    "creative_recommendations_json": dumps_compact(plan.creative_recommendations_json),
                    "comparisons_json": dumps_compact(plan.comparisons_json),
                    "evidence_refs_json": dumps_compact(plan.evidence_refs_json),
                    "rationale": plan.rationale.replace("\r", " ").replace("\n", " ").strip(),
                }
            )
