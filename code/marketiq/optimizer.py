"""Constraint-aware budget optimizer and independent hard-constraint validator."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .models import (
    CandidatePerformance,
    ConstraintViolation,
    EvidenceBundle,
)


def _clean_num(val: float) -> int | float:
    """Return int if val is whole, else rounded float."""
    r = round(val, 2)
    if abs(r - round(r)) < 1e-6:
        return int(round(r))
    return r


def optimize_budget(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
) -> tuple[list[dict[str, Any]], int | float]:
    """Allocate request budget across eligible, secondary-passing candidates under all caps."""
    req = bundle.request
    q_lower = req.question.lower()
    no_partial_blocks = "no partial blocks" in q_lower or "full-budget alternatives" in q_lower
    at_most_one_block = "at most one complete block" in q_lower or "use at most one" in q_lower

    fundable = [c for c in candidates if c.is_fundable and c.efficiency_score is not None]
    if not fundable:
        return [], _clean_num(req.budget_usd)

    # Sort by efficiency_score descending, then deterministic tie-breakers
    fundable.sort(
        key=lambda c: (
            -(c.efficiency_score or 0.0),
            -(c.qualifying_outcomes or 0),
            c.scope_id,
            c.ad_variant_id,
        )
    )

    remaining_budget = float(req.budget_usd)
    scope_remaining: dict[str, float] = {}
    for s in bundle.scopes:
        if s.eligible == 1:
            scope_remaining[s.scope_id] = float(s.max_spend_usd) if s.max_spend_usd is not None else float("inf")
        else:
            scope_remaining[s.scope_id] = 0.0

    allocations: list[dict[str, Any]] = []
    for c in fundable:
        if remaining_budget <= 1e-6:
            break
        sc_cap = scope_remaining.get(c.scope_id, 0.0)
        if sc_cap <= 1e-6:
            continue

        ad_cap = c.ad_limit.max_spend_usd if c.ad_limit is not None else float("inf")
        if ad_cap <= 1e-6:
            continue

        if no_partial_blocks and c.ad_limit is not None:
            block_amt = float(c.ad_limit.max_spend_usd)
            if remaining_budget + 1e-6 >= block_amt and sc_cap + 1e-6 >= block_amt:
                alloc = block_amt
            else:
                continue
        else:
            alloc = min(remaining_budget, sc_cap, ad_cap)

        alloc = round(alloc, 2)
        if alloc <= 0:
            continue

        allocations.append(
            {
                "ad_variant_id": c.ad_variant_id,
                "scope": {"scope_id": c.scope_id},
                "allocation_usd": _clean_num(alloc),
            }
        )
        remaining_budget = round(remaining_budget - alloc, 2)
        scope_remaining[c.scope_id] = round(sc_cap - alloc, 2)

        if at_most_one_block:
            break

    unallocated = _clean_num(max(0.0, round(req.budget_usd - sum(a["allocation_usd"] for a in allocations), 2)))
    return allocations, unallocated


def validate_allocations(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
    allocations: list[dict[str, Any]],
    unallocated_budget_usd: int | float,
) -> list[ConstraintViolation]:
    """Independently verify every hard constraint on the final allocation."""
    violations: list[ConstraintViolation] = []
    req = bundle.request
    scope_map = {s.scope_id: s for s in bundle.scopes}
    cand_map = {(c.ad_variant_id, c.scope_id): c for c in candidates}

    total_alloc = 0.0
    scope_totals: dict[str, float] = defaultdict(float)
    seen_pairs: set[tuple[str, str]] = set()

    for idx, item in enumerate(allocations):
        ad_id = item.get("ad_variant_id")
        scope_obj = item.get("scope") or {}
        scope_id = scope_obj.get("scope_id")
        amt = float(item.get("allocation_usd", 0))

        if amt <= 0:
            violations.append(
                ConstraintViolation(
                    code="NON_POSITIVE_ALLOCATION",
                    message=f"Allocation #{idx} has non-positive amount {amt}.",
                )
            )

        pair = (str(ad_id), str(scope_id))
        if pair in seen_pairs:
            violations.append(
                ConstraintViolation(
                    code="DUPLICATE_ALLOCATION",
                    message=f"Duplicate allocation for {pair}.",
                )
            )
        seen_pairs.add(pair)

        total_alloc += amt
        scope_totals[str(scope_id)] += amt

        sc = scope_map.get(str(scope_id))
        if sc is None:
            violations.append(
                ConstraintViolation(
                    code="UNKNOWN_SCOPE",
                    message=f"Scope {scope_id} does not belong to {req.case_id}.",
                )
            )
            continue

        if sc.eligible != 1:
            violations.append(
                ConstraintViolation(
                    code="INELIGIBLE_SCOPE",
                    message=f"Allocated to ineligible scope {scope_id}.",
                )
            )

        cand = cand_map.get(pair)
        if cand is None:
            violations.append(
                ConstraintViolation(
                    code="UNSUPPORTED_CANDIDATE",
                    message=f"No historical delivery evidence for {pair}.",
                )
            )
            continue

        if cand.secondary_status != "confirmed" or cand.meets_limit is not True:
            violations.append(
                ConstraintViolation(
                    code="SECONDARY_LIMIT_FAILED",
                    message=f"Candidate {pair} does not pass secondary limit ({cand.secondary_status}, meets={cand.meets_limit}).",
                )
            )

        if cand.ad_limit is not None and amt > cand.ad_limit.max_spend_usd + 1e-6:
            violations.append(
                ConstraintViolation(
                    code="AD_LIMIT_EXCEEDED",
                    message=f"Allocation ${amt} exceeds ad_limit ${cand.ad_limit.max_spend_usd} for {pair}.",
                )
            )

    for scope_id, sc_total in scope_totals.items():
        sc = scope_map.get(scope_id)
        if sc and sc.max_spend_usd is not None and sc_total > sc.max_spend_usd + 1e-6:
            violations.append(
                ConstraintViolation(
                    code="SCOPE_CAP_EXCEEDED",
                    message=f"Scope {scope_id} total ${sc_total} exceeds cap ${sc.max_spend_usd}.",
                )
            )

    if total_alloc > req.budget_usd + 1e-6:
        violations.append(
            ConstraintViolation(
                code="BUDGET_EXCEEDED",
                message=f"Total allocated ${total_alloc} exceeds budget ${req.budget_usd}.",
            )
        )

    expected_unalloc = round(req.budget_usd - total_alloc, 2)
    if abs(float(unallocated_budget_usd) - expected_unalloc) > 1e-4:
        violations.append(
            ConstraintViolation(
                code="BUDGET_RECONCILIATION_MISMATCH",
                message=f"unallocated_budget_usd={unallocated_budget_usd} != expected {expected_unalloc}.",
            )
        )

    return violations
