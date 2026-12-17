"""Unit, integration, API, and data-trap regression tests for MarketIQ AI (100% offline)."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from marketiq.api import MarketIQHandler
from marketiq.config import DATASET_DIR, LLMConfig, OUTPUT_CSV_PATH, _load_dotenv
from marketiq.llm_provider import LLMClient, load_resume_cache
from marketiq.metrics import check_operator, compute_candidates
from marketiq.optimizer import validate_allocations
from marketiq.pipeline import run_case
from marketiq.retrieval import DatasetStore, load_requests
from marketiq.serializer import OUTPUT_COLUMNS


class MarketIQTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = DatasetStore(DATASET_DIR)
        cls.sample_reqs = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        with (DATASET_DIR / "sample_output.csv").open("r", encoding="utf-8") as f:
            cls.sample_expected = {r["case_id"]: r for r in csv.DictReader(f)}

    def test_secondary_operators(self) -> None:
        self.assertTrue(check_operator(8.0, "<=", 8.0))
        self.assertFalse(check_operator(8.01, "<=", 8.0))
        self.assertTrue(check_operator(92.0, ">=", 92.0))
        self.assertFalse(check_operator(91.99, ">=", 92.0))

    def test_pending_and_ineligible_filtering_case_01_and_02(self) -> None:
        req_map = {r.case_id: r for r in self.sample_reqs}
        p1 = run_case(self.store, req_map["case_01"])
        self.assertEqual(p1.violations, [])
        funded_pairs_1 = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in p1.allocations_json}
        self.assertEqual(funded_pairs_1, {("ad_12", "scope_110"), ("ad_13", "scope_29")})

        p2 = run_case(self.store, req_map["case_02"])
        self.assertEqual(p2.violations, [])
        for a in p2.allocations_json:
            self.assertNotEqual(a["scope"]["scope_id"], "scope_41")

    def test_all_37_samples_exact_allocations_and_zero_violations(self) -> None:
        for req in self.sample_reqs:
            plan = run_case(self.store, req)
            self.assertEqual(plan.violations, [], f"Violations on {req.case_id}: {plan.violations}")
            exp_alloc = json.loads(self.sample_expected[req.case_id]["allocations_json"])
            exp_set = {(a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in exp_alloc}
            got_set = {(a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in plan.allocations_json}
            self.assertEqual(got_set, exp_set, f"Allocation mismatch on {req.case_id}")

    def test_snapshot_supersession_and_future_ad_limit_trap(self) -> None:
        scored_reqs = {r.case_id: r for r in load_requests(DATASET_DIR / "marketing_requests.csv")}
        bundle = self.store.retrieve_case_evidence(scored_reqs["case_44"])
        for _, lim in bundle.ad_limits.items():
            self.assertLessEqual(lim.effective_on, scored_reqs["case_44"].as_of)
            self.assertLessEqual(lim.reported_on, scored_reqs["case_44"].as_of)

    def test_env_loading_and_missing_api_key_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("TEST_MQ_VAR=hello_world\n", encoding="utf-8")
            os.environ.pop("TEST_MQ_VAR", None)
            _load_dotenv(env_file)
            self.assertEqual(os.environ.get("TEST_MQ_VAR"), "hello_world")
            os.environ.pop("TEST_MQ_VAR", None)

        with patch.dict(os.environ, {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": ""}, clear=False):
            cfg = LLMConfig.from_env()
            self.assertEqual(cfg.provider, "none")
            self.assertIsNone(cfg.api_key)

        with patch.dict(os.environ, {"LLM_PROVIDER": "groq", "GROQ_API_KEY": ""}, clear=False):
            cfg_g = LLMConfig.from_env()
            self.assertEqual(cfg_g.provider, "none")
            self.assertIsNone(cfg_g.api_key)

        with patch.dict(os.environ, {"LLM_PROVIDER": "groq", "LLM_MODEL": "llama3-70b", "GROQ_API_KEY": "gsk_test"}, clear=False):
            cfg_g2 = LLMConfig.from_env()
            self.assertEqual(cfg_g2.provider, "groq")
            self.assertEqual(cfg_g2.model, "openai/gpt-oss-20b")

    def test_creative_and_experiment_regression_cases(self) -> None:
        scored = {r.case_id: r for r in load_requests(DATASET_DIR / "marketing_requests.csv")}
        # case_91: text-only A/B test with $24/arm = $48 estimated cost
        p91 = run_case(self.store, scored["case_91"])
        self.assertEqual(p91.violations, [])
        self.assertTrue(len(p91.creative_recommendations_json) >= 1)
        prop91 = [c for c in p91.comparisons_json if c.get("status") == "proposed"]
        self.assertEqual(len(prop91), 1)
        self.assertEqual(prop91[0].get("estimated_cost_usd"), 48.0)

        # case_68: peer reference delivery_1977 grounded in peer ad metadata
        p68 = run_case(self.store, scored["case_68"])
        self.assertEqual(p68.violations, [])
        self.assertTrue(any(cr.get("source_id") == "delivery_1977" for cr in p68.creative_recommendations_json))

        # case_638: signed top 76% crop compliance rule without pixel fabrication
        p638 = run_case(self.store, scored["case_638"])
        self.assertEqual(p638.violations, [])
        self.assertTrue(any("76%" in cr.get("proposed_change", "") for cr in p638.creative_recommendations_json))

        # case_55: conditional zero-outcome gate respected
        p55 = run_case(self.store, scored["case_55"])
        self.assertEqual(p55.violations, [])

    def test_case_38_uncapped_eligible_scope_and_ineligible_exclusion(self) -> None:
        self.assertEqual(len(self.store.briefs_by_campaign), 30)
        scored = {r.case_id: r for r in load_requests(DATASET_DIR / "marketing_requests.csv")}
        p38 = run_case(self.store, scored["case_38"])
        self.assertEqual(p38.violations, [])
        self.assertEqual(p38.unallocated_budget_usd, 0)
        self.assertEqual(
            p38.allocations_json,
            [{"ad_variant_id": "ad_67", "scope": {"scope_id": "scope_329"}, "allocation_usd": 145}],
        )
        dm_scopes = {(d.get("scope") or {}).get("scope_id") for d in p38.decision_metrics_json}
        self.assertIn("scope_329", dm_scopes)
        self.assertNotIn("scope_330", dm_scopes)

    def test_case_59_ad_limit_contribution_and_projection(self) -> None:
        scored = {r.case_id: r for r in load_requests(DATASET_DIR / "marketing_requests.csv")}
        p59 = run_case(self.store, scored["case_59"])
        self.assertEqual(p59.violations, [])
        self.assertEqual(p59.unallocated_budget_usd, 0)
        self.assertEqual(
            p59.allocations_json,
            [{"ad_variant_id": "ad_101", "scope": {"scope_id": "scope_340"}, "allocation_usd": 135}],
        )

    def test_cases_642_643_worst_case_and_50_88_test_quotes(self) -> None:
        scored = {r.case_id: r for r in load_requests(DATASET_DIR / "marketing_requests.csv")}
        # case_642: 0/98 adjudicated + 2 unresolved -> 2.0% worst-case <= 2.0% -> ad_191 funded
        p642 = run_case(self.store, scored["case_642"])
        self.assertEqual(p642.allocations_json[0]["ad_variant_id"], "ad_191")
        # case_643: 1/98 adjudicated + 2 unresolved -> 3.0% worst-case > 2.0% -> ad_107 funded
        p643 = run_case(self.store, scored["case_643"])
        self.assertEqual(p643.allocations_json[0]["ad_variant_id"], "ad_107")

        # case_50: $51 unallocated >= $50 test cost, fits_budget=True, fits_deadline=True
        p50 = run_case(self.store, scored["case_50"])
        self.assertEqual(p50.unallocated_budget_usd, 51)
        prop50 = [c for c in p50.comparisons_json if c.get("status") == "proposed"]
        self.assertEqual(len(prop50), 1)
        self.assertEqual(prop50[0]["estimated_cost_usd"], 50.0)
        self.assertTrue(prop50[0]["fits_budget"])
        self.assertTrue(prop50[0]["fits_deadline"])

        # case_88: $17 unallocated < $50 test cost, fits_budget=False
        p88 = run_case(self.store, scored["case_88"])
        self.assertEqual(p88.unallocated_budget_usd, 17)
        prop88 = [c for c in p88.comparisons_json if c.get("status") == "proposed"]
        self.assertEqual(len(prop88), 1)
        self.assertEqual(prop88[0]["estimated_cost_usd"], 50.0)
        self.assertFalse(prop88[0]["fits_budget"])

    def test_groq_token_accounting_and_429_redaction_mocked(self) -> None:
        fake_key = "gsk_secret_test_123"
        cfg = LLMConfig(provider="groq", model="openai/gpt-oss-20b", api_key=fake_key, max_retries=1, backoff_base_seconds=0.0)
        req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        body = {
            "choices": [{"message": {"content": json.dumps({"rationale": "Groq mocked rationale."})}}],
            "usage": {"prompt_tokens": 210, "completion_tokens": 35},
        }
        with patch("httpx.post", return_value=httpx.Response(200, request=req, json=body)):
            client = LLMClient(config=cfg)
            res = client.synthesize_rationale("case_01", {"budget_usd": 180}, "fallback")
            self.assertTrue(res.used_llm)
            self.assertEqual(res.usage.provider, "groq")
            self.assertEqual(res.usage.input_tokens, 210)
            self.assertEqual(res.usage.output_tokens, 35)
            self.assertEqual(res.usage.total_tokens, 245)

        resp_429 = httpx.Response(429, request=req)
        with patch("httpx.post", side_effect=httpx.HTTPStatusError(f"429 {fake_key}", request=req, response=resp_429)) as mp:
            client2 = LLMClient(config=cfg)
            res2 = client2.synthesize_rationale("case_01", {"budget_usd": 180}, "det fallback")
            self.assertEqual(mp.call_count, 2)
            self.assertFalse(res2.used_llm)
            self.assertEqual(res2.rationale, "det fallback")
            self.assertNotIn(fake_key, res2.usage.error or "")

    def test_gemini_http_429_bounded_retries_and_secret_redaction(self) -> None:
        fake_key = "fake-secret-key-xyz-999"
        cfg = LLMConfig(
            provider="gemini",
            model="gemini-3.5-flash-lite",
            api_key=fake_key,
            max_retries=2,
            backoff_base_seconds=0.0,
        )
        req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent")
        resp_429 = httpx.Response(429, request=req)

        with patch("httpx.post", side_effect=httpx.HTTPStatusError(f"429 {fake_key}", request=req, response=resp_429)) as mock_post:
            client = LLMClient(config=cfg)
            res = client.synthesize_rationale("case_01", {"budget_usd": 180}, "deterministic fallback")
            self.assertEqual(mock_post.call_count, 3)  # 1 initial + 2 retries
            self.assertFalse(res.used_llm)
            self.assertEqual(res.rationale, "deterministic fallback")
            self.assertIsNotNone(res.usage)
            self.assertEqual(res.usage.retries, 2)
            self.assertNotIn(fake_key, res.usage.error or "")

    def test_gemini_token_accounting_with_mocked_http(self) -> None:
        cfg = LLMConfig(provider="gemini", model="gemini-3.5-flash-lite", api_key="fake-key", max_retries=0)
        req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent")
        body = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"rationale": "Gemini mocked rationale."})}]}}],
            "usageMetadata": {"promptTokenCount": 321, "candidatesTokenCount": 45},
        }
        resp_200 = httpx.Response(200, request=req, json=body)
        with patch("httpx.post", return_value=resp_200):
            client = LLMClient(config=cfg)
            res = client.synthesize_rationale("case_01", {"budget_usd": 180}, "fallback")
            self.assertTrue(res.used_llm)
            self.assertFalse(res.used_cache)
            self.assertEqual(res.usage.input_tokens, 321)
            self.assertEqual(res.usage.output_tokens, 45)
            self.assertEqual(res.usage.total_tokens, 366)

    def test_resume_cache_skips_completed_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_csv = tmp_dir / "output.csv"
            ulog_path = tmp_dir / "usage_log.json"
            with out_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
                w.writeheader()
                w.writerow({
                    "case_id": "case_done",
                    "allocations_json": "[]",
                    "unallocated_budget_usd": "100",
                    "decision_metrics_json": "[]",
                    "creative_recommendations_json": "[]",
                    "comparisons_json": "[]",
                    "evidence_refs_json": "[]",
                    "rationale": "Cached live Gemini rationale.",
                })
            ulog_path.write_text(
                json.dumps({
                    "records": [
                        {"case_id": "case_done", "provider": "gemini", "model": "gemini-3.5-flash-lite", "success": True, "is_mock": False, "input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                        {"case_id": "case_failed", "provider": "gemini", "model": "gemini-3.5-flash-lite", "success": False, "is_mock": False},
                    ]
                }),
                encoding="utf-8",
            )
            cache = load_resume_cache(out_csv, ulog_path)
            self.assertIn("case_done", cache)
            self.assertNotIn("case_failed", cache)

            calls: list[str] = []
            cfg = LLMConfig(provider="mock", model="mock-model", api_key="mock-key")
            client = LLMClient(
                config=cfg,
                mock_fn=lambda s, p: (calls.append(p["case_id"]) or json.dumps({"rationale": "Retried rationale."})),
                resume_cache=cache,
            )
            r1 = client.synthesize_rationale("case_done", {"case_id": "case_done"}, "det")
            r2 = client.synthesize_rationale("case_failed", {"case_id": "case_failed"}, "det")
            self.assertTrue(r1.used_cache)
            self.assertEqual(r1.rationale, "Cached live Gemini rationale.")
            self.assertFalse(r2.used_cache)
            self.assertEqual(calls, ["case_failed"])

    def test_llm_mock_and_malformed_repair_fallback(self) -> None:
        cfg = LLMConfig(provider="mock", model="mock-model", api_key="mock-key", max_retries=1, backoff_base_seconds=0.0)
        client_bad = LLMClient(config=cfg, mock_fn=lambda sys_p, payload: "not valid json")
        res_bad = client_bad.synthesize_rationale("case_01", {"budget_usd": 180}, "safe deterministic fallback")
        self.assertFalse(res_bad.used_llm)
        self.assertEqual(res_bad.rationale, "safe deterministic fallback")
        self.assertIsNotNone(res_bad.validation_error)

    def test_independent_validator_catches_budget_violation(self) -> None:
        req = self.sample_reqs[0]
        bundle = self.store.retrieve_case_evidence(req)
        cands = compute_candidates(bundle)
        bad_alloc = [{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 9999}]
        viols = validate_allocations(bundle, cands, bad_alloc, 0)
        self.assertIn("BUDGET_EXCEEDED", {v.code for v in viols})

    def test_output_csv_schema_and_500_rows(self) -> None:
        if not OUTPUT_CSV_PATH.is_file():
            self.skipTest("output.csv not generated yet")
        with OUTPUT_CSV_PATH.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, OUTPUT_COLUMNS)
            rows = list(reader)
        self.assertEqual(len(rows), 500)

    def test_dashboard_api_endpoints_offline(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), MarketIQHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with httpx.Client(trust_env=False) as c:
                for ep in ["/api/health", "/api/overview", "/api/activity?limit=5", "/api/cases?limit=3", "/api/cases/case_36", "/api/evaluation"]:
                    r = c.get(f"http://127.0.0.1:{port}{ep}")
                    self.assertEqual(r.status_code, 200, f"Failed {ep}")
                r404 = c.get(f"http://127.0.0.1:{port}/api/cases/does_not_exist")
                self.assertEqual(r404.status_code, 404)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
