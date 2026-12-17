"""Configurable LLM provider abstraction with structured JSON validation, 429 backoff, caching, and genuine usage accounting."""

from __future__ import annotations

import csv
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import LLMConfig

# Verified public per-1M token pricing (USD) for supported models when tokens are reported
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
}


@dataclass
class UsageRecord:
    case_id: str
    operation: str
    provider: str
    model: str
    success: bool
    latency_ms: float
    retries: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    estimated_cost_usd: float | None
    error: str | None = None
    is_mock: bool = False
    cached: bool = False


@dataclass
class LLMSynthesisResult:
    rationale: str
    used_llm: bool
    used_cache: bool = False
    usage: UsageRecord | None = None
    raw_json: dict[str, Any] | None = None
    validation_error: str | None = None


def load_resume_cache(output_csv: Path, usage_log_path: Path) -> dict[str, tuple[str, dict[str, Any]]]:
    """Load previously succeeded live LLM rationales and usage records for --resume."""
    if not output_csv.is_file() or not usage_log_path.is_file():
        return {}
    try:
        ulog = json.loads(usage_log_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    succ_by_case: dict[str, dict[str, Any]] = {}
    for rec in ulog.get("records", []):
        if rec.get("success") and not rec.get("is_mock") and rec.get("case_id"):
            succ_by_case[rec["case_id"]] = rec
    if not succ_by_case:
        return {}

    cache: dict[str, tuple[str, dict[str, Any]]] = {}
    with output_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cid = row.get("case_id", "")
            if cid in succ_by_case and (row.get("rationale") or "").strip():
                cache[cid] = (row["rationale"].strip(), succ_by_case[cid])
    return cache


class LLMClient:
    """Provider-agnostic LLM client with bounded retries, 429 handling, resume cache, and deterministic fallback."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        mock_fn: Callable[[str, dict[str, Any]], str] | None = None,
        resume_cache: dict[str, tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.config = config or LLMConfig.from_env()
        self.mock_fn = mock_fn
        self.resume_cache = resume_cache or {}
        self.usage_log: list[UsageRecord] = []
        self._lock = threading.Lock()
        self._rate_lock = threading.Lock()
        self._last_call_ts: float = 0.0

    @property
    def is_live_configured(self) -> bool:
        return self.config.provider in ("openai", "anthropic", "gemini", "groq") and bool(self.config.api_key)

    def _pace(self) -> None:
        if self.config.min_interval_seconds <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            wait = self.config.min_interval_seconds - (now - self._last_call_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_call_ts = time.monotonic()

    def _sanitize_error(self, msg: str) -> str:
        if self.config.api_key and self.config.api_key in msg:
            return msg.replace(self.config.api_key, "[REDACTED]")
        return msg

    def synthesize_rationale(
        self,
        case_id: str,
        context_payload: dict[str, Any],
        deterministic_rationale: str,
    ) -> LLMSynthesisResult:
        """Synthesize an evidence-backed rationale via cache, configured LLM, or deterministic fallback."""
        if case_id in self.resume_cache:
            cached_rationale, prev_rec = self.resume_cache[case_id]
            rec = UsageRecord(
                case_id=case_id,
                operation=prev_rec.get("operation", "synthesize_rationale"),
                provider=prev_rec.get("provider", self.config.provider),
                model=prev_rec.get("model", self.config.model),
                success=True,
                latency_ms=0.0,
                retries=0,
                input_tokens=prev_rec.get("input_tokens"),
                output_tokens=prev_rec.get("output_tokens"),
                total_tokens=prev_rec.get("total_tokens"),
                estimated_cost_usd=prev_rec.get("estimated_cost_usd"),
                error=None,
                is_mock=False,
                cached=True,
            )
            with self._lock:
                self.usage_log.append(rec)
            return LLMSynthesisResult(
                rationale=cached_rationale,
                used_llm=True,
                used_cache=True,
                usage=rec,
            )

        if self.config.provider == "none" and self.mock_fn is None:
            return LLMSynthesisResult(rationale=deterministic_rationale, used_llm=False)

        system_prompt = (
            "You are MarketIQ AI, a marketing intelligence agent. "
            "Given verified campaign evidence, computed metrics, and constraint-validated budget allocations, "
            "return ONLY valid JSON with a single key `rationale` (1-3 concise sentences). "
            "Cite only numbers, IDs, and facts present in the payload. Never invent metrics or override allocations."
        )
        user_prompt = json.dumps(context_payload, ensure_ascii=False)

        start = time.perf_counter()
        retries = 0
        last_error: str | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                raw_text, in_tok, out_tok = self._dispatch(system_prompt, user_prompt)
                parsed = self._parse_and_validate(raw_text)
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                tot_tok = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None
                cost = self._estimate_cost(in_tok, out_tok)
                rec = UsageRecord(
                    case_id=case_id,
                    operation="synthesize_rationale",
                    provider=self.config.provider,
                    model=self.config.model,
                    success=True,
                    latency_ms=latency_ms,
                    retries=retries,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=tot_tok,
                    estimated_cost_usd=cost,
                    is_mock=(self.config.provider == "mock" or self.mock_fn is not None),
                    cached=False,
                )
                with self._lock:
                    self.usage_log.append(rec)
                return LLMSynthesisResult(
                    rationale=str(parsed["rationale"]).strip(),
                    used_llm=True,
                    used_cache=False,
                    usage=rec,
                    raw_json=parsed,
                )
            except Exception as exc:
                last_error = self._sanitize_error(str(exc))
                if attempt < self.config.max_retries:
                    retries += 1
                    sleep_s = self.config.backoff_base_seconds * (2.0 ** attempt)
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                        ra = exc.response.headers.get("Retry-After")
                        if ra and ra.isdigit():
                            sleep_s = min(float(ra), 5.0)
                    if sleep_s > 0:
                        time.sleep(min(sleep_s, 5.0))

        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        rec = UsageRecord(
            case_id=case_id,
            operation="synthesize_rationale",
            provider=self.config.provider,
            model=self.config.model,
            success=False,
            latency_ms=latency_ms,
            retries=retries,
            input_tokens=None,
            output_tokens=None,
            total_tokens=None,
            estimated_cost_usd=None,
            error=last_error,
            is_mock=(self.config.provider == "mock" or self.mock_fn is not None),
            cached=False,
        )
        with self._lock:
            self.usage_log.append(rec)
        return LLMSynthesisResult(
            rationale=deterministic_rationale,
            used_llm=False,
            used_cache=False,
            usage=rec,
            validation_error=last_error,
        )

    def _dispatch(self, system_prompt: str, user_prompt: str) -> tuple[str, int | None, int | None]:
        if self.mock_fn is not None or self.config.provider == "mock":
            if self.mock_fn is None:
                raise RuntimeError("Mock provider selected without mock_fn.")
            text = self.mock_fn(system_prompt, json.loads(user_prompt))
            return text, 0, 0

        if self.config.provider == "openai":
            self._pace()
            return self._call_openai_compatible(
                "https://api.openai.com/v1/chat/completions", system_prompt, user_prompt
            )
        if self.config.provider == "groq":
            self._pace()
            return self._call_openai_compatible(
                "https://api.groq.com/openai/v1/chat/completions", system_prompt, user_prompt
            )
        if self.config.provider == "anthropic":
            self._pace()
            return self._call_anthropic(system_prompt, user_prompt)
        if self.config.provider == "gemini":
            self._pace()
            return self._call_gemini(system_prompt, user_prompt)
        raise RuntimeError(f"Unsupported LLM provider: {self.config.provider}")

    def _call_openai_compatible(
        self, url: str, system_prompt: str, user_prompt: str
    ) -> tuple[str, int | None, int | None]:
        resp = httpx.post(
            url,
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.config.model,
                "temperature": self.config.temperature,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=self.config.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return text, usage.get("prompt_tokens"), usage.get("completion_tokens")

    def _call_anthropic(self, system_prompt: str, user_prompt: str) -> tuple[str, int | None, int | None]:
        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": str(self.config.api_key),
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": self.config.model,
                "max_tokens": 512,
                "temperature": self.config.temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            },
            timeout=self.config.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data["content"][0]["text"]
        usage = data.get("usage") or {}
        return text, usage.get("input_tokens"), usage.get("output_tokens")

    def _call_gemini(self, system_prompt: str, user_prompt: str) -> tuple[str, int | None, int | None]:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.config.model}:generateContent"
        )
        resp = httpx.post(
            url,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": str(self.config.api_key),
            },
            json={
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": self.config.temperature,
                    "responseMimeType": "application/json",
                },
            },
            timeout=self.config.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata") or {}
        return text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount")

    @staticmethod
    def _parse_and_validate(raw_text: str) -> dict[str, Any]:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("rationale"), str) or not parsed["rationale"].strip():
            raise ValueError("Model JSON must be an object with a non-empty string 'rationale'.")
        return parsed

    def _estimate_cost(self, in_tok: int | None, out_tok: int | None) -> float | None:
        if in_tok is None or out_tok is None or self.config.provider == "mock":
            return None
        rates = MODEL_PRICING_PER_1M.get(self.config.model)
        if rates is None:
            return None
        return round((in_tok * rates[0] + out_tok * rates[1]) / 1_000_000.0, 6)
