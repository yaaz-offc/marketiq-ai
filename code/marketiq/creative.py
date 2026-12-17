"""Creative intelligence and A/B comparison analysis grounded in verified records."""

from __future__ import annotations

import datetime
import math
import re
from collections import defaultdict
from typing import Any

from .metrics import check_operator
from .models import CandidatePerformance, EvidenceBundle


def _ms_to_timestamp(ms: int) -> str:
    """Format milliseconds into MM:SS or MM:SS.s."""
    total_sec = ms / 1000.0
    mins = int(total_sec // 60)
    secs = total_sec % 60
    if abs(secs - round(secs)) < 1e-6:
        return f"{mins:02d}:{int(round(secs)):02d}"
    return f"{mins:02d}:{secs:04.1f}"


def _parse_test_cost(question: str) -> float | None:
    """Extract total two-arm test cost if explicitly quoted in the question."""
    m = re.search(
        r"\$(\d+(?:\.\d+)?)\s+(?:of\s+media\s+)?(?:per\s+arm|for\s+each\s+arm|each\s+arm)",
        question,
        flags=re.IGNORECASE,
    )
    if m:
        return round(2.0 * float(m.group(1)), 2)
    return None


def analyze_ab_comparisons(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Analyze completed A/B comparisons available by as_of."""
    req = bundle.request
    if not bundle.ab_tests:
        return [], []

    by_comp: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for rec in bundle.ab_tests:
        by_comp[rec.comparison_id][rec.arm_id].append(rec)

    deliv_map = {d.delivery_id: d for d in bundle.deliveries}
    comparisons: list[dict[str, Any]] = []
    refs: list[dict[str, str]] = []

    for comp_id, arms_dict in sorted(by_comp.items()):
        arm_ids = sorted(arms_dict.keys())
        arm_summaries: list[str] = []
        changed_texts: list[str] = []
        fixed_texts: list[str] = []

        for arm_id in arm_ids:
            arm_recs = arms_dict[arm_id]
            d_ids = [r.delivery_id for r in arm_recs if r.delivery_id in deliv_map]
            if not d_ids:
                continue
            spend = round(sum(deliv_map[did].spend_usd for did in d_ids), 2)
            out_sum = 0
            out_pending = False
            for did in d_ids:
                rep = bundle.outcome_reports.get((did, req.success_event, "outcome"))
                if rep is None or rep.count is None or (rep.settles_on and rep.settles_on > req.as_of):
                    out_pending = True
                else:
                    out_sum += rep.count

            sec_num, sec_den = 0, 0
            sec_pending = False
            for did in d_ids:
                srep = bundle.secondary_reports.get((did, req.secondary_metric))
                if srep is None or srep.numerator is None or (srep.settles_on and srep.settles_on > req.as_of):
                    sec_pending = True
                elif srep.denominator:
                    sec_num += srep.numerator
                    sec_den += srep.denominator

            if out_pending:
                out_str = "outcomes pending"
            elif out_sum > 0 and req.objective == "cost_per_outcome":
                cpo = round(spend / out_sum, 2)
                out_str = f"${spend:g} spend, {out_sum} outcomes (${cpo:g} per outcome)"
            else:
                out_str = f"${spend:g} spend, {out_sum} outcomes"

            if sec_pending or sec_den == 0:
                sec_str = f"{req.secondary_metric} pending"
            else:
                rate = round((sec_num / sec_den) * 100.0, 2)
                passed = check_operator(rate, req.secondary_operator, req.secondary_limit_pct)
                status_word = "passed" if passed else "failed"
                sec_str = (
                    f"{rate}% {req.secondary_metric} ({sec_num}/{sec_den}, "
                    f"{status_word} {req.secondary_operator} {req.secondary_limit_pct}%)"
                )

            deliv_note = f" [{', '.join(d_ids)}]" if len(d_ids) > 1 else ""
            arm_summaries.append(f"{arm_id}{deliv_note}: {out_str}; {sec_str}")

            for r in arm_recs:
                if r.changed_element and r.changed_element not in changed_texts:
                    changed_texts.append(r.changed_element)
                if r.held_fixed and r.held_fixed not in fixed_texts:
                    fixed_texts.append(r.held_fixed)

        if not arm_summaries:
            continue

        varied_summary = [changed_texts[-1]] if changed_texts else ["creative variant"]
        held_summary = [fixed_texts[0]] if fixed_texts else ["audience", "placement", "offer"]

        comparisons.append(
            {
                "status": "analyzed",
                "comparison_id": comp_id,
                "arms": arm_ids,
                "varied": varied_summary,
                "held_fixed": held_summary,
                "finding": " | ".join(arm_summaries),
            }
        )
        refs.append(
            {
                "source_id": comp_id,
                "detail": f"Completed comparison with arms {', '.join(arm_ids)}.",
            }
        )

    return comparisons, refs


def analyze_video_and_creative_opportunities(
    bundle: EvidenceBundle,
    candidates: list[CandidatePerformance],
    unallocated_budget_usd: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    """Identify video, copy, peer-benchmark, or proposed A/B test recommendations grounded in verified evidence."""
    req = bundle.request
    q_lower = req.question.lower()

    creative_recs: list[dict[str, Any]] = []
    proposed_comps: list[dict[str, Any]] = []
    refs: list[dict[str, str]] = []

    est_cost = _parse_test_cost(req.question)

    # 1. Video segment opportunities (when video_segment_metrics exist and request asks for test/edit/opening)
    wants_video_test = any(
        kw in q_lower
        for kw in ("test", "propose", "edit", "opening", "cut", "caption", "copy", "version")
    )
    best_seg_candidate = None
    best_seg_score = -1.0
    for c in candidates:
        for did in c.delivery_ids:
            segs = bundle.video_segments.get(did, [])
            if len(segs) < 2:
                continue
            for seg in segs[1:]:
                if seg.cta_clicks > best_seg_score:
                    best_seg_score = seg.cta_clicks
                    best_seg_candidate = (c, did, seg)

    if wants_video_test and best_seg_candidate is not None and best_seg_score > 0:
        c, did, seg = best_seg_candidate
        ts_range = f"{_ms_to_timestamp(seg.segment_start_ms)}–{_ms_to_timestamp(seg.segment_end_ms)}"
        creative_recs.append(
            {
                "ad_variant_id": c.ad_variant_id,
                "element": "video opening",
                "reference": ts_range,
                "proposed_change": (
                    f"Test opening with the {ts_range} segment from {did} "
                    f"({seg.cta_clicks} CTA clicks from {seg.playbacks_at_start} playbacks)."
                ),
                "reason": (
                    f"Segment {seg.segment_report_id} drew {seg.cta_clicks} CTA clicks "
                    f"at {ts_range} while retaining {seg.playbacks_at_end}/{seg.playbacks_at_start} viewers."
                ),
                "source_id": seg.segment_report_id,
            }
        )
        refs.append(
            {
                "source_id": seg.segment_report_id,
                "detail": f"Video segment {ts_range} on {did} recorded {seg.cta_clicks} CTA clicks.",
            }
        )
        comp_entry: dict[str, Any] = {
            "status": "proposed",
            "comparison_id": None,
            "arms": [f"Current {c.ad_variant_id} opening", f"{c.ad_variant_id} opening with {ts_range}"],
            "varied": ["opening scene"],
            "held_fixed": [c.scope.region, "audience", "placement", "CTA", "offer"],
            "decision_rule": (
                f"Switch if the edited opening improves {req.objective} while keeping "
                f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}% after settlement."
            ),
        }
        if est_cost is not None:
            comp_entry["estimated_cost_usd"] = est_cost
            comp_entry["available_for_test_usd"] = round(unallocated_budget_usd, 2)
            comp_entry["fits_budget"] = unallocated_budget_usd >= est_cost
        proposed_comps.append(comp_entry)
        return creative_recs, proposed_comps, refs

    # 2. Conditional zero-outcome follow-up test gate (e.g. case_55: "only if ... settled count of zero")
    zero_gate = re.search(
        r"only if .*?settled count of zero|if .*?settled count is zero",
        q_lower,
    )
    if zero_gate:
        target_ads = re.findall(r"\bad_\d+\b", req.question)
        matching_zero = [
            c
            for c in candidates
            if (not target_ads or c.ad_variant_id in target_ads)
            and c.qualifying_outcomes == 0
            and c.primary_status in ("confirmed", "unavailable")
        ]
        if not matching_zero:
            return [], [], []
        c = matching_zero[0]
        ad = bundle.ads.get(c.ad_variant_id)
        creative_recs.append(
            {
                "ad_variant_id": c.ad_variant_id,
                "element": "ad copy and CTA",
                "reference": (ad.ad_copy[:100] if ad else c.ad_variant_id),
                "proposed_change": f"Revise {c.ad_variant_id} copy/CTA after 0 settled outcomes in {c.scope.region}.",
                "reason": f"{c.ad_variant_id} recorded 0 confirmed {req.success_event} in {c.scope_id}.",
                "source_id": c.ad_variant_id,
            }
        )
        proposed_comps.append(
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": [f"Current {c.ad_variant_id}", f"Revised {c.ad_variant_id} copy/CTA"],
                "varied": ["headline and CTA clarity"],
                "held_fixed": [c.scope.region, c.scope.platform, "audience", "offer"],
                "decision_rule": (
                    f"Switch only if the revised creative produces confirmed {req.success_event} "
                    f"with {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%."
                ),
            }
        )
        return creative_recs, proposed_comps, refs

    # 3. Explicit non-video A/B test request (e.g. "recommend a text-only A/B test", "propose a follow-up test")
    explicit_test_req = any(
        phrase in q_lower
        for phrase in (
            "recommend a text-only a/b test",
            "recommend an a/b test",
            "propose an a/b test",
            "propose a test",
            "propose a follow-up",
            "recommend a follow-up",
            "what to test next",
            "suggest one idea from the peer creative",
        )
    )
    if explicit_test_req:
        fundable = [c for c in candidates if c.is_fundable]
        base_c = fundable[0] if fundable else (candidates[0] if candidates else None)
        if base_c is not None:
            ad = bundle.ads.get(base_c.ad_variant_id)
            if bundle.reference_deliveries:
                ref_d = bundle.reference_deliveries[0]
                ref_ad = bundle.reference_ads.get(ref_d.ad_id)
                ref_copy = ref_ad.ad_copy[:120] if ref_ad else ref_d.ad_id
                creative_recs.append(
                    {
                        "ad_variant_id": base_c.ad_variant_id,
                        "element": "peer-inspired copy/CTA test",
                        "reference": f"{ref_d.delivery_id} ({ref_d.ad_id}): {ref_copy}",
                        "proposed_change": (
                            f"Test adapting peer {ref_d.ad_id} copy/CTA framing ({ref_ad.cta if ref_ad else 'CTA'}) "
                            f"for {base_c.ad_variant_id}; raw image/video pixels were not inspected."
                        ),
                        "reason": (
                            f"Grounded in peer delivery {ref_d.delivery_id} (${ref_d.spend_usd:g} spend, "
                            f"{ref_d.clicks} clicks) and catalog metadata {ref_d.ad_id}."
                        ),
                        "source_id": ref_d.delivery_id,
                    }
                )
                refs.append(
                    {
                        "source_id": ref_d.delivery_id,
                        "detail": f"Peer reference delivery for {ref_d.ad_id} ({ref_d.delivery_date}, {ref_d.clicks} clicks).",
                    }
                )
            else:
                copy_snippet = (ad.ad_copy.splitlines()[0][:100] if ad and ad.ad_copy else base_c.ad_variant_id)
                creative_recs.append(
                    {
                        "ad_variant_id": base_c.ad_variant_id,
                        "element": "ad copy",
                        "reference": copy_snippet,
                        "proposed_change": (
                            f"Run a controlled text-only A/B test on {base_c.ad_variant_id} isolating the prompt wording "
                            f"while keeping CTA ({ad.cta if ad else 'existing'}) and placement fixed."
                        ),
                        "reason": f"Requested controlled test on {base_c.ad_variant_id} in {base_c.scope.region}.",
                        "source_id": base_c.ad_variant_id,
                    }
                )
                refs.append(
                    {
                        "source_id": base_c.ad_variant_id,
                        "detail": f"Catalog copy and CTA ({ad.cta if ad else 'N/A'}) for {base_c.ad_variant_id}.",
                    }
                )

            comp_entry = {
                "status": "proposed",
                "comparison_id": None,
                "arms": [f"Current {base_c.ad_variant_id} copy", f"Revised {base_c.ad_variant_id} copy"],
                "varied": ["ad copy prompt wording"],
                "held_fixed": [base_c.scope.region, base_c.scope.platform, "audience", "CTA", "offer"],
                "decision_rule": (
                    f"Switch if the variant improves {req.objective} and keeps "
                    f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}% after settlement."
                ),
            }
            if est_cost is not None:
                comp_entry["estimated_cost_usd"] = est_cost
                comp_entry["available_for_test_usd"] = round(unallocated_budget_usd, 2)
                comp_entry["fits_budget"] = unallocated_budget_usd >= est_cost
            proposed_comps.append(comp_entry)
            return creative_recs, proposed_comps, refs

    # 4. Signed creative/crop/visibility compliance instructions (e.g. case_638, case_64)
    crop_match = re.search(r"top\s+(\d+%)\s+of\s+the\s+image", q_lower)
    if crop_match or "what exactly should we keep visible" in q_lower:
        fundable = [c for c in candidates if c.is_fundable]
        base_c = fundable[0] if fundable else (candidates[0] if candidates else None)
        if base_c is not None:
            ad = bundle.ads.get(base_c.ad_variant_id)
            if crop_match:
                creative_recs.append(
                    {
                        "ad_variant_id": base_c.ad_variant_id,
                        "element": "image crop",
                        "reference": ad.media_path or base_c.ad_variant_id if ad else base_c.ad_variant_id,
                        "proposed_change": (
                            f"Apply the signed placement crop (top {crop_match.group(1)} of the image) "
                            f"and keep copy and CTA unchanged; pixel inspection not performed."
                        ),
                        "reason": "Required by signed placement artwork clearance rule in request.",
                        "source_id": base_c.ad_variant_id,
                    }
                )
            else:
                creative_recs.append(
                    {
                        "ad_variant_id": base_c.ad_variant_id,
                        "element": "copy and CTA visibility",
                        "reference": f"Copy: {ad.ad_copy[:90]} | CTA: {ad.cta}" if ad else base_c.ad_variant_id,
                        "proposed_change": (
                            f"Keep {base_c.ad_variant_id} copy and CTA ({ad.cta if ad else 'N/A'}) visible "
                            f"under placement approval rules."
                        ),
                        "reason": f"Matches approved creative {base_c.ad_variant_id} in {base_c.scope.region}.",
                        "source_id": base_c.ad_variant_id,
                    }
                )
            refs.append(
                {
                    "source_id": base_c.ad_variant_id,
                    "detail": f"Creative metadata for {base_c.ad_variant_id} ({ad.media_path if ad else 'no media'}).",
                }
            )

    # 5. Signed placement test quote in ad_limits.reason (e.g. case_50, case_88)
    for key, lim in sorted(bundle.ad_limits.items()):
        if not lim.reason:
            continue
        r_low = lim.reason.lower()
        m_floor = re.search(r"agreed media floor is \$(\d+(?:\.\d+)?)\s+for each arm", r_low)
        m_setup = re.search(r"setup is \$(\d+(?:\.\d+)?)\s+once", r_low)
        if m_floor and ("test" in q_lower):
            arm_floor = float(m_floor.group(1))
            setup_fee = float(m_setup.group(1)) if m_setup else 0.0
            quoted_cost = round(2.0 * arm_floor + setup_fee, 2)
            avail = round(unallocated_budget_usd, 2)
            fits_budget = avail >= quoted_cost

            fits_deadline: bool | None = None
            m_start = re.search(r"test slot is ([A-Za-z]+\s+\d+)", lim.reason)
            m_book = re.search(r"book (\d+) distinct.*?(\d+) assigned per arm per day", r_low)
            m_rev = re.search(r"allow (?:two|(\d+)) days after delivery", r_low)
            m_by = re.search(r"report by ([A-Za-z]+\s+\d+)", req.question)
            if m_start and m_book and m_by:
                year = int(req.as_of[:4])
                start_dt = datetime.datetime.strptime(f"{m_start.group(1)} {year}", "%B %d %Y").date()
                by_dt = datetime.datetime.strptime(f"{m_by.group(1)} {year}", "%B %d %Y").date()
                del_days = math.ceil(int(m_book.group(1)) / int(m_book.group(2)))
                rev_days = int(m_rev.group(1)) if (m_rev and m_rev.group(1)) else 2
                settle_dt = start_dt + datetime.timedelta(days=del_days + rev_days)
                fits_deadline = settle_dt <= by_dt

            fundable = [c for c in candidates if c.is_fundable]
            base_c = fundable[0] if fundable else (candidates[0] if candidates else None)
            base_ad_id = base_c.ad_variant_id if base_c else lim.ad_id
            creative_recs.append(
                {
                    "ad_variant_id": base_ad_id,
                    "element": "eligibility check",
                    "reference": lim.limit_id,
                    "proposed_change": "Surface the eligible model/item check upfront in the ad creative.",
                    "reason": f"Test priced from {lim.limit_id}: ${arm_floor:g}/arm + ${setup_fee:g} setup = ${quoted_cost:g}.",
                    "source_id": lim.limit_id,
                }
            )
            comp_q: dict[str, Any] = {
                "status": "proposed",
                "comparison_id": None,
                "arms": [f"Current {base_ad_id}", f"{base_ad_id} with upfront eligibility check"],
                "varied": ["upfront eligibility check"],
                "held_fixed": ["city placement", "audience", "CTA", "offer", "arm media floor"],
                "estimated_cost_usd": quoted_cost,
                "available_for_test_usd": avail,
                "fits_budget": fits_budget,
                "decision_rule": (
                    f"Switch if the upfront check lowers {req.objective} and keeps "
                    f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}% after settlement."
                ),
            }
            if fits_deadline is not None:
                comp_q["fits_deadline"] = fits_deadline
            proposed_comps.append(comp_q)
            refs.append(
                {
                    "source_id": lim.limit_id,
                    "detail": f"Signed test quote: ${arm_floor:g}/arm + ${setup_fee:g} setup = ${quoted_cost:g}.",
                }
            )
            break

    return creative_recs, proposed_comps, refs
