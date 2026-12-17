"""End-to-end MarketIQ AI orchestration pipeline with bounded LLM concurrency and genuine usage logging."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .config import EVALUATION_DIR, OUTPUT_CSV_PATH, TRACES_DIR
from .creative import analyze_ab_comparisons, analyze_video_and_creative_opportunities
from .llm_provider import LLMClient, load_resume_cache
from .metrics import compute_candidates
from .models import CandidatePerformance, CasePlan, EvidenceBundle, MarketingRequest
from .optimizer import optimize_budget, validate_allocations
from .retrieval import DatasetStore, load_requests
from .serializer import write_output_csv


def _build_decision_metrics_json(candidates: list[CandidatePerformance]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for c in candidates:
        if c.scope.eligible != 1:
            continue
        items.append(
            {
                "ad_variant_id": c.ad_variant_id,
                "scope": {"scope_id": c.scope_id},
                "spend_usd": c.spend_usd,
                "qualifying_outcomes": c.qualifying_outcomes,
                "primary": {
                    "name": c.primary_name,
                    "unit": c.primary_unit,
                    "value": c.primary_value,
                    "status": c.primary_status,
                },
                "secondary": {
                    "name": c.secondary_name,
                    "unit": c.secondary_unit,
                    "value": c.secondary_value,
                    "status": c.secondary_status,
                    "limit": c.secondary_limit,
                    "operator": c.secondary_operator,
                    "meets_limit": c.meets_limit,
                },
            }
        )
    return items


def _build_evidence_refs(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
    extra_refs: list[dict[str, str]],
) -> list[dict[str, str]]:
    req = bundle.request
    refs: list[dict[str, str]] = [
        {
            "source_id": req.case_id,
            "detail": (
                f"Objective {req.objective} for {req.success_event}; budget ${req.budget_usd:g}; "
                f"secondary {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}%; "
                f"cutoff {req.as_of}."
            ),
        }
    ]
    seen: set[str] = {req.case_id}

    for sc in bundle.scopes:
        if sc.scope_id not in seen:
            seen.add(sc.scope_id)
            elig_str = "Eligible" if sc.eligible == 1 else "Ineligible"
            cap_str = f"${sc.max_spend_usd:g}" if sc.max_spend_usd is not None else "N/A"
            refs.append(
                {
                    "source_id": sc.scope_id,
                    "detail": f"{elig_str} placement in {sc.region} ({sc.platform}). Spend cap {cap_str}.",
                }
            )

    for c in candidates:
        if c.scope.eligible != 1:
            continue
        for did in c.delivery_ids:
            if did not in seen:
                seen.add(did)
                refs.append(
                    {
                        "source_id": did,
                        "detail": f"{c.ad_variant_id} ran in {c.scope.region} ({c.scope_id}) with ${c.spend_usd:g} spend.",
                    }
                )
        for rid in c.outcome_report_ids:
            if rid not in seen:
                seen.add(rid)
                refs.append(
                    {
                        "source_id": rid,
                        "detail": f"{c.scope.region} outcome report for {c.ad_variant_id}: {c.qualifying_outcomes}.",
                    }
                )
        for srid in c.secondary_report_ids:
            if srid not in seen:
                seen.add(srid)
                if c.secondary_status == "confirmed":
                    det = (
                        f"{c.secondary_name} was {c.secondary_numerator} of "
                        f"{c.secondary_denominator} ({c.secondary_value}%)."
                    )
                else:
                    det = f"{c.secondary_name} is {c.secondary_status}."
                refs.append({"source_id": srid, "detail": det})
        if c.ad_limit and c.ad_limit.limit_id not in seen:
            seen.add(c.ad_limit.limit_id)
            refs.append(
                {
                    "source_id": c.ad_limit.limit_id,
                    "detail": f"Ad limit ${c.ad_limit.max_spend_usd:g} for {c.ad_variant_id} in {c.scope_id}.",
                }
            )

    for er in extra_refs:
        if er["source_id"] not in seen:
            seen.add(er["source_id"])
            refs.append(er)

    return refs


def _build_deterministic_rationale(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
    allocations: list[dict[str, Any]],
    unallocated: int | float,
    ab_comps: list[dict[str, Any]] | None = None,
    creative_recs: list[dict[str, Any]] | None = None,
    proposed_comps: list[dict[str, Any]] | None = None,
) -> str:
    req = bundle.request
    cand_map = {(c.ad_variant_id, c.scope_id): c for c in candidates}
    sentences: list[str] = []

    if not allocations:
        reasons: list[str] = []
        for c in candidates:
            if c.ineligible_reason and c.ineligible_reason not in reasons:
                reasons.append(c.ineligible_reason)
        blocker_summary = " ".join(reasons[:3]) if reasons else "No eligible placement met all evidence and secondary limits."
        sentences.append(f"Leave all ${req.budget_usd:g} unallocated as of {req.as_of}. {blocker_summary}")
    else:
        parts: list[str] = []
        for a in allocations:
            c = cand_map[(a["ad_variant_id"], a["scope"]["scope_id"])]
            parts.append(
                f"Fund {c.ad_variant_id} in {c.scope.region} ({c.scope_id}) for ${a['allocation_usd']:g} "
                f"({c.primary_name}={c.primary_value} {c.primary_unit}, "
                f"{c.secondary_name}={c.secondary_value}% {c.secondary_operator} {c.secondary_limit:g}%)"
            )
        sentences.append("; ".join(parts) + ".")
        if float(unallocated) > 0:
            sentences.append(f"Leave ${unallocated:g} unallocated due to scope/ad caps or excluded placements.")

        # Summarize notable excluded/pending candidates for decision transparency
        excluded_notes: list[str] = []
        for c in candidates:
            if not c.is_fundable and c.scope.eligible == 1 and (c.secondary_status == "pending" or c.meets_limit is False):
                if c.secondary_status == "pending":
                    excluded_notes.append(f"{c.ad_variant_id} in {c.scope.region} ({c.scope_id}) pending")
                elif c.meets_limit is False:
                    excluded_notes.append(
                        f"{c.ad_variant_id} in {c.scope.region} ({c.scope_id}) failed {c.secondary_name} ({c.secondary_value}%)"
                    )
            if len(excluded_notes) >= 2:
                break
        if excluded_notes:
            sentences.append("Excluded: " + "; ".join(excluded_notes) + ".")

    if ab_comps:
        comp_ids = [c["comparison_id"] for c in ab_comps if c.get("comparison_id")]
        if comp_ids:
            sentences.append(f"Analyzed completed A/B comparison(s): {', '.join(comp_ids)}.")

    if creative_recs or proposed_comps:
        cr_parts: list[str] = []
        if creative_recs:
            cr0 = creative_recs[0]
            ref_txt = f" ({cr0['reference']})" if cr0.get("reference") else ""
            cr_parts.append(f"creative edit on {cr0.get('ad_variant_id') or 'new variant'}{ref_txt}")
        if proposed_comps:
            pc0 = proposed_comps[0]
            if "fits_budget" in pc0:
                cr_parts.append(
                    f"proposed A/B test (${pc0.get('estimated_cost_usd'):g}, fits_budget={pc0.get('fits_budget')})"
                )
            else:
                cr_parts.append("proposed follow-up A/B test")
        sentences.append("Recommended: " + "; ".join(cr_parts) + ".")

    return " ".join(sentences)


def run_case(
    store: DatasetStore,
    req: MarketingRequest,
    llm_client: LLMClient | None = None,
) -> CasePlan:
    """Execute the full MarketIQ AI pipeline for a single marketing request."""
    bundle = store.retrieve_case_evidence(req)
    candidates = compute_candidates(bundle)
    allocations, unallocated = optimize_budget(bundle, candidates)
    violations = validate_allocations(bundle, candidates, allocations, unallocated)

    ab_comps, ab_refs = analyze_ab_comparisons(bundle, candidates)
    creative_recs, proposed_comps, cr_refs = analyze_video_and_creative_opportunities(
        bundle, candidates, float(unallocated)
    )
    comparisons = ab_comps + proposed_comps
    decision_metrics = _build_decision_metrics_json(candidates)
    evidence_refs = _build_evidence_refs(bundle, candidates, ab_refs + cr_refs)

    det_rationale = _build_deterministic_rationale(
        bundle, candidates, allocations, unallocated, ab_comps, creative_recs, proposed_comps
    )
    if llm_client is not None:
        llm_payload = {
            "case_id": req.case_id,
            "objective": req.objective,
            "budget_usd": req.budget_usd,
            "allocations": allocations,
            "unallocated_budget_usd": unallocated,
            "top_candidates": decision_metrics[:6],
            "comparisons": comparisons,
        }
        synth = llm_client.synthesize_rationale(req.case_id, llm_payload, det_rationale)
        rationale = synth.rationale
    else:
        rationale = det_rationale

    return CasePlan(
        case_id=req.case_id,
        allocations_json=allocations,
        unallocated_budget_usd=unallocated,
        decision_metrics_json=decision_metrics,
        creative_recommendations_json=creative_recs,
        comparisons_json=comparisons,
        evidence_refs_json=evidence_refs,
        rationale=rationale,
        violations=violations,
    )


def save_usage_log(client: LLMClient, total_requests: int) -> Path:
    """Persist genuine LLM usage records to code/evaluation/usage_log.json."""
    EVALUATION_DIR.mkdir(parents=True, exist_ok=True)
    log_path = EVALUATION_DIR / "usage_log.json"
    records = [asdict(r) for r in client.usage_log]
    payload = {
        "total_requests": total_requests,
        "provider": client.config.provider,
        "model": client.config.model,
        "records": records,
    }
    log_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return log_path


def run_all(
    requests_csv: Path,
    output_csv: Path = OUTPUT_CSV_PATH,
    llm_client: LLMClient | None = None,
    max_workers: int | None = None,
    resume: bool = False,
    limit: int | None = None,
) -> tuple[list[CasePlan], LLMClient]:
    """Run the pipeline across all requests in a CSV and write output.csv + usage_log.json."""
    store = DatasetStore()
    reqs = load_requests(requests_csv)
    if llm_client is not None:
        client = llm_client
    else:
        cache = load_resume_cache(output_csv, EVALUATION_DIR / "usage_log.json") if resume else {}
        client = LLMClient(resume_cache=cache)

    # Determine which uncached requests are allowed live LLM calls (respecting --limit)
    live_allowed: set[str] = set()
    for r in reqs:
        if r.case_id in client.resume_cache:
            continue
        if limit is None or len(live_allowed) < limit:
            live_allowed.add(r.case_id)

    def _run_one(r: MarketingRequest) -> CasePlan:
        use_client = client if (r.case_id in client.resume_cache or r.case_id in live_allowed) else None
        return run_case(store, r, use_client)

    workers = max_workers if max_workers is not None else client.config.max_workers
    if client.is_live_configured and workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            plans = list(pool.map(_run_one, reqs))
    else:
        plans = [_run_one(req) for req in reqs]

    write_output_csv(plans, output_csv)
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    save_usage_log(client, len(reqs))
    return plans, client
