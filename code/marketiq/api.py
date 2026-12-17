"""HTTP API server for the MarketIQ AI Marketing Intelligence Dashboard (100% offline/read-only)."""

from __future__ import annotations

import csv
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from marketiq.config import DATASET_DIR, EVALUATION_DIR, LLMConfig, OUTPUT_CSV_PATH, REPO_ROOT
from marketiq.metrics import compute_candidates
from marketiq.pipeline import run_case
from marketiq.retrieval import DatasetStore, load_requests


class AppState:
    def __init__(self) -> None:
        self.store = DatasetStore(DATASET_DIR)
        self.requests = load_requests(DATASET_DIR / "marketing_requests.csv")
        self.req_map = {r.case_id: r for r in self.requests}
        self.output_rows: dict[str, dict[str, Any]] = {}
        self._load_output_csv()

    def _load_output_csv(self) -> None:
        if not OUTPUT_CSV_PATH.is_file():
            return
        with OUTPUT_CSV_PATH.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                self.output_rows[row["case_id"]] = {
                    "case_id": row["case_id"],
                    "allocations": json.loads(row["allocations_json"]),
                    "unallocated_budget_usd": float(row["unallocated_budget_usd"]),
                    "decision_metrics": json.loads(row["decision_metrics_json"]),
                    "creative_recommendations": json.loads(row["creative_recommendations_json"]),
                    "comparisons": json.loads(row["comparisons_json"]),
                    "evidence_refs": json.loads(row["evidence_refs_json"]),
                    "rationale": row["rationale"],
                }


STATE = AppState()


def _read_usage_stats() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cfg = LLMConfig.from_env()
    usage_log_path = EVALUATION_DIR / "usage_log.json"
    if not usage_log_path.is_file():
        return (
            {
                "llm_provider": cfg.provider,
                "llm_model": cfg.model,
                "llm_calls": 0,
                "llm_success": 0,
                "llm_fallback": len(STATE.requests),
                "llm_cached": 0,
                "total_input_tokens": 0,
                "total_output_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": None,
            },
            [],
        )
    ulog = json.loads(usage_log_path.read_text(encoding="utf-8"))
    recs = [r for r in ulog.get("records", []) if not r.get("is_mock")]
    succ = [r for r in recs if r.get("success")]
    cached = [r for r in succ if r.get("cached")]
    new_live = [r for r in succ if not r.get("cached")]
    det_count = max(0, len(STATE.requests) - len(succ))
    in_tok = sum(r.get("input_tokens") or 0 for r in succ)
    out_tok = sum(r.get("output_tokens") or 0 for r in succ)
    costs = [r["estimated_cost_usd"] for r in succ if r.get("estimated_cost_usd") is not None]
    return (
        {
            "llm_provider": ulog.get("provider", cfg.provider),
            "llm_model": ulog.get("model", cfg.model),
            "llm_calls": len(recs),
            "llm_success": len(succ),
            "llm_new": len(new_live),
            "llm_cached": len(cached),
            "llm_fallback": det_count,
            "total_input_tokens": in_tok,
            "total_output_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
            "estimated_cost_usd": round(sum(costs), 6) if costs else None,
        },
        recs,
    )


def _read_eval_counts() -> dict[str, Any]:
    eval_path = EVALUATION_DIR / "evaluation.md"
    if not eval_path.is_file():
        return {"eval_passed": None, "eval_failed": None, "pass_rate_pct": None}
    text = eval_path.read_text(encoding="utf-8")
    p_m = re.search(r"\*\*Passed:\*\*\s*(\d+)", text)
    f_m = re.search(r"\*\*Failed:\*\*\s*(\d+)", text)
    r_m = re.search(r"\*\*Pass Rate:\*\*\s*([\d.]+)%", text)
    return {
        "eval_passed": int(p_m.group(1)) if p_m else None,
        "eval_failed": int(f_m.group(1)) if f_m else None,
        "pass_rate_pct": float(r_m.group(1)) if r_m else None,
    }


class MarketIQHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_json(204, {})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            cfg = LLMConfig.from_env()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "product": "MarketIQ AI",
                    "cases_loaded": len(STATE.requests),
                    "plans_loaded": len(STATE.output_rows),
                    "llm_provider": cfg.provider,
                    "llm_model": cfg.model,
                },
            )
            return

        if path == "/api/overview":
            total_budget = round(sum(r.budget_usd for r in STATE.requests), 2)
            total_alloc = round(
                sum(
                    sum(float(a["allocation_usd"]) for a in STATE.output_rows[r.case_id]["allocations"])
                    for r in STATE.requests
                    if r.case_id in STATE.output_rows
                ),
                2,
            )
            total_unalloc = round(total_budget - total_alloc, 2)
            by_obj: dict[str, int] = {}
            for r in STATE.requests:
                by_obj[r.objective] = by_obj.get(r.objective, 0) + 1
            cases_with_creative = sum(1 for v in STATE.output_rows.values() if v["creative_recommendations"])
            cases_with_comp = sum(1 for v in STATE.output_rows.values() if v["comparisons"])
            llm_stats, _ = _read_usage_stats()
            eval_stats = _read_eval_counts()
            self._send_json(
                200,
                {
                    "total_cases": len(STATE.requests),
                    "plans_generated": len(STATE.output_rows),
                    "total_budget_usd": total_budget,
                    "total_allocated_usd": total_alloc,
                    "total_unallocated_usd": total_unalloc,
                    "utilization_pct": round(100.0 * total_alloc / total_budget, 2) if total_budget else 0.0,
                    "objectives": by_obj,
                    "cases_with_creative_recs": cases_with_creative,
                    "cases_with_comparisons": cases_with_comp,
                    **llm_stats,
                    **eval_stats,
                },
            )
            return

        if path == "/api/activity":
            status_filter = qs.get("status", [""])[0]
            limit = int(qs.get("limit", ["100"])[0])
            llm_stats, recs = _read_usage_stats()
            filtered = []
            for r in recs:
                st = "cached" if r.get("cached") else ("success" if r.get("success") else "fallback")
                if status_filter and st != status_filter:
                    continue
                filtered.append(
                    {
                        "case_id": r.get("case_id"),
                        "provider": r.get("provider"),
                        "model": r.get("model"),
                        "status": st,
                        "latency_ms": r.get("latency_ms"),
                        "retries": r.get("retries"),
                        "input_tokens": r.get("input_tokens"),
                        "output_tokens": r.get("output_tokens"),
                        "total_tokens": r.get("total_tokens"),
                        "error": (r.get("error") or "").splitlines()[0] if r.get("error") else None,
                    }
                )
                if len(filtered) >= limit:
                    break
            self._send_json(200, {"summary": llm_stats, "events": filtered, "total_events": len(recs)})
            return

        if path == "/api/cases":
            q = (qs.get("q", [""])[0]).lower()
            obj_filter = qs.get("objective", [""])[0]
            limit = int(qs.get("limit", ["100"])[0])
            _, recs = _read_usage_stats()
            rec_map = {r.get("case_id"): r for r in recs}
            items = []
            for r in STATE.requests:
                if obj_filter and r.objective != obj_filter:
                    continue
                if q and q not in r.case_id.lower() and q not in r.question.lower() and q not in r.campaign_id.lower():
                    continue
                out = STATE.output_rows.get(r.case_id)
                alloc_usd = round(sum(float(a["allocation_usd"]) for a in out["allocations"]), 2) if out else 0.0
                rec = rec_map.get(r.case_id)
                items.append(
                    {
                        "case_id": r.case_id,
                        "campaign_id": r.campaign_id,
                        "as_of": r.as_of,
                        "budget_usd": r.budget_usd,
                        "allocated_usd": alloc_usd,
                        "unallocated_budget_usd": out["unallocated_budget_usd"] if out else r.budget_usd,
                        "objective": r.objective,
                        "secondary_metric": r.secondary_metric,
                        "secondary_operator": r.secondary_operator,
                        "secondary_limit_pct": r.secondary_limit_pct,
                        "question": r.question,
                        "used_llm": bool(rec and rec.get("success")),
                        "llm_provider": rec.get("provider") if (rec and rec.get("success")) else "deterministic",
                        "llm_cached": bool(rec and rec.get("cached")),
                    }
                )
                if len(items) >= limit:
                    break
            self._send_json(200, {"cases": items, "total_requests": len(STATE.requests)})
            return

        if path.startswith("/api/cases/"):
            case_id = path.split("/api/cases/", 1)[1]
            req = STATE.req_map.get(case_id)
            if req is None:
                self._send_json(404, {"error": f"Unknown case_id: {case_id}"})
                return
            bundle = STATE.store.retrieve_case_evidence(req)
            cands = compute_candidates(bundle)
            plan = run_case(STATE.store, req)  # deterministic, 0 LLM calls
            saved_out = STATE.output_rows.get(case_id)
            _, recs = _read_usage_stats()
            llm_status = {"used_llm": False, "provider": "none", "model": "deterministic-fallback", "cached": False}
            for rec in recs:
                if rec.get("case_id") == case_id:
                    llm_status = {
                        "used_llm": bool(rec.get("success")),
                        "provider": rec.get("provider"),
                        "model": rec.get("model"),
                        "cached": bool(rec.get("cached")),
                        "input_tokens": rec.get("input_tokens"),
                        "output_tokens": rec.get("output_tokens"),
                        "latency_ms": rec.get("latency_ms"),
                        "error": (rec.get("error") or "").splitlines()[0] if rec.get("error") else None,
                    }
                    break
            rationale_text = saved_out["rationale"] if saved_out and llm_status.get("used_llm") else plan.rationale
            self._send_json(
                200,
                {
                    "request": {
                        "case_id": req.case_id,
                        "campaign_id": req.campaign_id,
                        "question": req.question,
                        "as_of": req.as_of,
                        "decision_deadline": req.decision_deadline,
                        "budget_usd": req.budget_usd,
                        "objective": req.objective,
                        "success_event": req.success_event,
                        "secondary_metric": req.secondary_metric,
                        "secondary_operator": req.secondary_operator,
                        "secondary_limit_pct": req.secondary_limit_pct,
                    },
                    "brief": bundle.brief_text,
                    "warnings": bundle.warnings,
                    "ads": {
                        aid: {
                            "ad_id": ad.ad_id,
                            "ad_copy": ad.ad_copy,
                            "cta": ad.cta,
                            "ad_source": ad.ad_source,
                            "brand": ad.brand,
                            "media_path": ad.media_path,
                        }
                        for aid, ad in bundle.ads.items()
                    },
                    "candidates": [
                        {
                            "ad_variant_id": c.ad_variant_id,
                            "scope_id": c.scope_id,
                            "region": c.scope.region,
                            "platform": c.scope.platform,
                            "eligible": c.scope.eligible == 1,
                            "scope_cap_usd": c.scope.max_spend_usd,
                            "ad_limit_usd": c.ad_limit.max_spend_usd if c.ad_limit else None,
                            "spend_usd": c.spend_usd,
                            "qualifying_outcomes": c.qualifying_outcomes,
                            "primary_value": c.primary_value,
                            "primary_status": c.primary_status,
                            "secondary_value": c.secondary_value,
                            "secondary_status": c.secondary_status,
                            "meets_limit": c.meets_limit,
                            "is_fundable": c.is_fundable,
                            "ineligible_reason": c.ineligible_reason,
                        }
                        for c in cands
                    ],
                    "plan": {
                        "allocations": plan.allocations_json,
                        "unallocated_budget_usd": plan.unallocated_budget_usd,
                        "creative_recommendations": plan.creative_recommendations_json,
                        "comparisons": plan.comparisons_json,
                        "evidence_refs": plan.evidence_refs_json,
                        "rationale": rationale_text,
                        "deterministic_rationale": plan.rationale,
                        "llm_status": llm_status,
                        "violations": [{"code": v.code, "message": v.message} for v in plan.violations],
                    },
                },
            )
            return

        if path == "/api/evaluation":
            eval_md = (
                (EVALUATION_DIR / "evaluation.md").read_text(encoding="utf-8")
                if (EVALUATION_DIR / "evaluation.md").is_file()
                else ""
            )
            usage_md = (
                (EVALUATION_DIR / "usage_report.md").read_text(encoding="utf-8")
                if (EVALUATION_DIR / "usage_report.md").is_file()
                else ""
            )
            artifacts = [
                {"name": "output.csv", "exists": OUTPUT_CSV_PATH.is_file(), "size_bytes": OUTPUT_CSV_PATH.stat().st_size if OUTPUT_CSV_PATH.is_file() else 0},
                {"name": "code.zip", "exists": (REPO_ROOT / "code.zip").is_file(), "size_bytes": (REPO_ROOT / "code.zip").stat().st_size if (REPO_ROOT / "code.zip").is_file() else 0},
                {"name": "code/evaluation/evaluation.md", "exists": (EVALUATION_DIR / "evaluation.md").is_file(), "size_bytes": (EVALUATION_DIR / "evaluation.md").stat().st_size if (EVALUATION_DIR / "evaluation.md").is_file() else 0},
                {"name": "code/evaluation/usage_report.md", "exists": (EVALUATION_DIR / "usage_report.md").is_file(), "size_bytes": (EVALUATION_DIR / "usage_report.md").stat().st_size if (EVALUATION_DIR / "usage_report.md").is_file() else 0},
                {"name": "log.txt", "exists": (REPO_ROOT / "log.txt").is_file(), "size_bytes": (REPO_ROOT / "log.txt").stat().st_size if (REPO_ROOT / "log.txt").is_file() else 0},
            ]
            self._send_json(
                200,
                {
                    "evaluation_summary_lines": eval_md.splitlines()[:15],
                    "usage_report_lines": usage_md.splitlines(),
                    "artifacts": artifacts,
                },
            )
            return

        self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    server = ThreadingHTTPServer((host, port), MarketIQHandler)
    print(f"MarketIQ AI API listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    serve()
