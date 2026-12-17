"""Configuration and environment loading for MarketIQ AI."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(dotenv_path: Path) -> None:
    """Load key=value pairs from .env if present without overriding existing env vars."""
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


REPO_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = REPO_ROOT / "code"
DATASET_DIR = REPO_ROOT / "dataset"
EVALUATION_DIR = CODE_DIR / "evaluation"
TRACES_DIR = EVALUATION_DIR / "traces"
OUTPUT_CSV_PATH = REPO_ROOT / "output.csv"

_load_dotenv(REPO_ROOT / ".env")
_load_dotenv(CODE_DIR / ".env")


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    api_key: str | None
    timeout_seconds: float = 30.0
    max_retries: int = 2
    backoff_base_seconds: float = 0.5
    max_workers: int = 2
    min_interval_seconds: float = 0.0
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.environ.get("LLM_PROVIDER", "auto").strip().lower()
        model = os.environ.get("LLM_MODEL", "").strip()
        timeout_seconds = float(os.environ.get("LLM_TIMEOUT_SECONDS", "30.0"))
        max_retries = max(0, min(5, int(os.environ.get("LLM_MAX_RETRIES", "2"))))
        backoff_base = max(0.0, float(os.environ.get("LLM_BACKOFF_BASE_SECONDS", "0.5")))
        max_workers = max(1, min(8, int(os.environ.get("LLM_MAX_WORKERS", "2"))))
        min_interval = max(0.0, float(os.environ.get("LLM_MIN_INTERVAL_SECONDS", "0.0")))

        openai_key = os.environ.get("OPENAI_API_KEY", "").strip() or None
        anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip() or None
        gemini_key = (
            os.environ.get("GEMINI_API_KEY", "").strip()
            or os.environ.get("GOOGLE_API_KEY", "").strip()
            or None
        )
        groq_key = os.environ.get("GROQ_API_KEY", "").strip() or None

        if provider == "auto":
            if openai_key:
                provider = "openai"
            elif anthropic_key:
                provider = "anthropic"
            elif gemini_key:
                provider = "gemini"
            elif groq_key:
                provider = "groq"
            else:
                provider = "none"

        key_map = {
            "openai": openai_key,
            "anthropic": anthropic_key,
            "gemini": gemini_key,
            "groq": groq_key,
            "mock": "mock-key",
            "none": None,
        }
        default_models = {
            "openai": "gpt-4o-mini",
            "anthropic": "claude-3-5-sonnet-latest",
            "gemini": "gemini-3.5-flash-lite",
            "groq": "openai/gpt-oss-20b",
            "mock": "mock-model",
            "none": "deterministic-fallback",
        }
        selected_key = key_map.get(provider)
        selected_model = model or default_models.get(provider, "deterministic-fallback")
        if provider == "gemini" and selected_model == "gemini-2.5-flash":
            selected_model = "gemini-3.5-flash-lite"
        if provider == "groq" and selected_model in ("llama3-70b", "llama3-70b-8192", "llama-3.3-70b-versatile"):
            selected_model = "openai/gpt-oss-20b"
        if provider in ("openai", "anthropic", "gemini", "groq") and not selected_key:
            # Provider requested without key -> safe deterministic fallback
            provider = "none"
            selected_model = "deterministic-fallback"

        return cls(
            provider=provider,
            model=selected_model,
            api_key=selected_key,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            backoff_base_seconds=backoff_base,
            max_workers=max_workers,
            min_interval_seconds=min_interval,
        )
