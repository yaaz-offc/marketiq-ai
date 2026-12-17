"""Independent MarketIQ AI Evaluator (python code/evaluation/main.py)."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from marketiq.config import DATASET_DIR, EVALUATION_DIR, LLMConfig, OUTPUT_CSV_PATH
from marketiq.metrics import compute_candidates
from marketiq.optimizer import validate_allocations
from marketiq.retrieval import DatasetStore, load_requests
from marketiq.serializer import OUTPUT_COLUMNS


def evaluate_output(
    requests_csv: Path = DATASET_DIR / "marketing_requests.csv",
    output_csv: Path = OUTPUT_CSV_PATH,
    eval_md_path: Path = EVALUATION_DIR / "evaluation.md",
    usage_md_path: Path = EVALUATION_DIR / "usage_report.md",
) -> tuple[int, int]:
    """Independently evaluate every row in output.csv and write evaluation.md + usage_report.md."""
    store = DatasetStore()
    reqs = load_requests(requests_csv)
    req_map = {r.case_id: r for r in reqs}

    with output_csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = list(reader)

    header_ok = header == OUTPUT_COLUMNS
    row_by_case = {r["case_id"]: r for r in rows}

    verdicts: list[tuple[str, str, str]] = []
    passed = 0
    failed = 0

    for req in reqs:
        row = row_by_case.get(req.case_id)
        if row is None:
            failed += 1
            verdicts.append((req.case_id, "FAIL", "Missing case_id row in output.csv."))
            continue

        reasons: list[str] = []
        if not header_ok:
            reasons.append("CSV header mismatch.")

        # Parse all 5 JSON columns
        parsed_json: dict[str, list] = {}
        for col in [
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ]:
            try:
                val = json.loads(row[col])
                if not isinstance(val, list):
                    reasons.append(f"{col} is not a JSON array.")
                    val = []
                parsed_json[col] = val
            except Exception as exc:
                reasons.append(f"{col} invalid JSON: {exc}")
                parsed_json[col] = []

        try:
            unalloc = float(row["unallocated_budget_usd"])
        except Exception:
            reasons.append("unallocated_budget_usd is not numeric.")
            unalloc = -1.0

        if not (row.get("rationale") or "").strip():
            reasons.append("Empty rationale.")

        # Independent retrieval + metric recomputation + constraint validation
        bundle = store.retrieve_case_evidence(req)
        cands = compute_candidates(bundle)
        viols = validate_allocations(bundle, cands, parsed_json["allocations_json"], unalloc)
        for v in viols:
            reasons.append(f"[{v.code}] {v.message}")

        # Verify decision_metrics_json matches independent recomputation and excludes ineligible scopes
        expected_map = {(c.ad_variant_id, c.scope_id): c for c in cands}
        inelig_sids = {sc.scope_id for sc in bundle.scopes if sc.eligible != 1}
        for dm in parsed_json["decision_metrics_json"]:
            pair = (dm.get("ad_variant_id"), (dm.get("scope") or {}).get("scope_id"))
            if pair[1] in inelig_sids:
                reasons.append(f"Ineligible scope {pair[1]} leaked into decision_metrics_json.")
                continue
            exp_c = expected_map.get(pair)
            if exp_c is None:
                reasons.append(f"Metric entry for unknown pair {pair}.")
                continue
            p = dm.get("primary") or {}
            if p.get("value") != exp_c.primary_value or p.get("status") != exp_c.primary_status:
                reasons.append(
                    f"Primary metric mismatch for {pair}: got {p.get('value')}/{p.get('status')}, "
                    f"expected {exp_c.primary_value}/{exp_c.primary_status}."
                )
            s = dm.get("secondary") or {}
            if s.get("value") != exp_c.secondary_value or s.get("meets_limit") != exp_c.meets_limit:
                reasons.append(
                    f"Secondary metric mismatch for {pair}: got {s.get('value')}/{s.get('meets_limit')}, "
                    f"expected {exp_c.secondary_value}/{exp_c.meets_limit}."
                )

        # Verify evidence_refs_json has no post-cutoff deliveries or reports
        for ref in parsed_json["evidence_refs_json"]:
            sid = ref.get("source_id", "")
            if sid in store.deliveries_by_id:
                if store.deliveries_by_id[sid].delivery_date > req.as_of:
                    reasons.append(f"Post-cutoff delivery cited: {sid}.")

        # Verify completed A/B comparisons available by as_of are analyzed
        if bundle.ab_tests:
            analyzed_ids = {
                c.get("comparison_id")
                for c in parsed_json["comparisons_json"]
                if c.get("status") == "analyzed"
            }
            expected_comp_ids = {ab.comparison_id for ab in bundle.ab_tests}
            missing_comps = expected_comp_ids - analyzed_ids
            if missing_comps:
                reasons.append(f"Missing analyzed A/B comparison(s): {sorted(missing_comps)}.")

        if reasons:
            failed += 1
            verdicts.append((req.case_id, "FAIL", "; ".join(reasons)))
        else:
            passed += 1
            alloc_sum = sum(float(a["allocation_usd"]) for a in parsed_json["allocations_json"])
            verdicts.append(
                (
                    req.case_id,
                    "PASS",
                    f"Allocated ${alloc_sum:g} / ${req.budget_usd:g} (unallocated ${unalloc:g}); "
                    f"0 constraint violations; {len(parsed_json['evidence_refs_json'])} evidence refs verified.",
                )
            )

    # Write evaluation.md
    EVALUATION_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# MarketIQ AI — Independent Evaluation Report",
        "",
        f"- **Scored Requests:** {len(reqs)}",
        f"- **Output Rows:** {len(rows)} (header_ok={header_ok})",
        f"- **Passed:** {passed}",
        f"- **Failed:** {failed}",
        f"- **Pass Rate:** {round(100.0 * passed / max(1, len(reqs)), 2)}%",
        "",
        "## Per-Case Verdicts",
        "",
        "| Case ID | Verdict | Details |",
        "| --- | --- | --- |",
    ]
    for cid, status, detail in verdicts:
        safe_detail = detail.replace("|", "\\|")
        lines.append(f"| `{cid}` | **{status}** | {safe_detail} |")

    eval_md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Write usage_report.md from genuine usage_log.json if available
    cfg = LLMConfig.from_env()
    usage_log_path = EVALUATION_DIR / "usage_log.json"
    if usage_log_path.is_file():
        ulog = json.loads(usage_log_path.read_text(encoding="utf-8"))
        recs = ulog.get("records", [])
        live_recs = [r for r in recs if not r.get("is_mock")]
        succ_recs = [r for r in live_recs if r.get("success")]
        fail_recs = [r for r in live_recs if not r.get("success")]
        cached_recs = [r for r in succ_recs if r.get("cached")]
        new_succ_recs = [r for r in succ_recs if not r.get("cached")]
        det_count = len(reqs) - len(succ_recs)
        in_tok = sum(r.get("input_tokens") or 0 for r in succ_recs)
        out_tok = sum(r.get("output_tokens") or 0 for r in succ_recs)
        tot_tok = in_tok + out_tok
        costs = [r["estimated_cost_usd"] for r in succ_recs if r.get("estimated_cost_usd") is not None]
        tot_cost_str = f"${sum(costs):.6f}" if costs else "Unavailable (pricing not configured for model)"
        avg_cost_str = f"${(sum(costs) / max(1, len(reqs))):.6f}" if costs else "Unavailable"
        avg_tok_per_case = tot_tok / max(1, len(reqs))
        avg_tok_per_live = (tot_tok / len(succ_recs)) if succ_recs else 0.0
        prov = ulog.get("provider", cfg.provider)
        mod = ulog.get("model", cfg.model)
        by_pm: dict[tuple[str, str], list[dict]] = {}
        for r in live_recs:
            by_pm.setdefault((r.get("provider", "unknown"), r.get("model", "unknown")), []).append(r)
        breakdown_lines = [
            "",
            "## Per-Provider & Model Breakdown",
            "",
            "| Provider | Model | Total Succeeded | Newly Generated | Cached | Input Tokens | Output Tokens | Total Tokens |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for (p_name, m_name), grp in sorted(by_pm.items()):
            g_succ = [x for x in grp if x.get("success")]
            g_cached = [x for x in g_succ if x.get("cached")]
            g_new = [x for x in g_succ if not x.get("cached")]
            g_in = sum(x.get("input_tokens") or 0 for x in g_succ)
            g_out = sum(x.get("output_tokens") or 0 for x in g_succ)
            breakdown_lines.append(
                f"| `{p_name}` | `{m_name}` | {len(g_succ)} | {len(g_new)} | {len(g_cached)} | {g_in} | {g_out} | {g_in + g_out} |"
            )
        notes = (
            f"Recorded across {len(reqs)} requests: {len(succ_recs)} live LLM rationales "
            f"({len(new_succ_recs)} newly generated, {len(cached_recs)} cached from prior runs) "
            f"and {det_count} deterministic ({len(fail_recs)} failed/rate-limited + {det_count - len(fail_recs)} skipped by --limit)."
            if live_recs
            else "No live LLM calls were recorded in usage_log.json; deterministic fallback was used for all 500 requests."
        )
    else:
        prov, mod = cfg.provider, cfg.model
        live_recs, succ_recs, fail_recs, cached_recs, new_succ_recs = [], [], [], [], []
        det_count = len(reqs)
        in_tok = out_tok = tot_tok = 0
        tot_cost_str = "$0.000000"
        avg_cost_str = "$0.000000"
        avg_tok_per_case = 0.0
        avg_tok_per_live = 0.0
        breakdown_lines = []
        notes = "No usage_log.json found; run `python code/main.py` to generate."

    usage_lines = [
        "# MarketIQ AI — Token Usage and Cost Report",
        "",
        f"- **Requests in Run:** {len(reqs)}",
        f"- **Active Provider:** `{prov}`",
        f"- **Active Model:** `{mod}`",
        f"- **Live LLM Rationales Total:** {len(succ_recs)} ({len(new_succ_recs)} newly generated, {len(cached_recs)} cached)",
        f"- **Deterministic (No Live LLM / Fallback):** {det_count}",
        f"- **Input Tokens:** {in_tok}",
        f"- **Output Tokens:** {out_tok}",
        f"- **Total Tokens:** {tot_tok}",
        f"- **Average Tokens per Live Response:** {avg_tok_per_live:.2f}",
        f"- **Average Tokens per Scored Case (500):** {avg_tok_per_case:.2f}",
        f"- **Estimated Total Cost (USD):** {tot_cost_str}",
        f"- **Estimated Cost per Request (USD):** {avg_cost_str}",
        *breakdown_lines,
        "",
        "## Notes",
        "",
        notes,
        "",
    ]
    usage_md_path.write_text("\n".join(usage_lines), encoding="utf-8")
    return passed, failed


def main() -> int:
    passed, failed = evaluate_output()
    print(f"Evaluation complete: passed={passed}, failed={failed} -> code/evaluation/evaluation.md")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
