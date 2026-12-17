"""Official entry point for MarketIQ AI (python code/main.py)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from marketiq.config import DATASET_DIR, OUTPUT_CSV_PATH
from marketiq.pipeline import run_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MarketIQ AI Campaign Budget & Intelligence Pipeline")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse previously succeeded live LLM rationales from output.csv + usage_log.json and only retry failed/missing cases.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of uncached live LLM calls to attempt in this run (remaining cases use deterministic fallback).",
    )
    args = parser.parse_args(argv)

    requests_csv = DATASET_DIR / "marketing_requests.csv"
    plans, client = run_all(
        requests_csv=requests_csv,
        output_csv=OUTPUT_CSV_PATH,
        resume=args.resume,
        limit=args.limit,
    )
    total_violations = sum(len(p.violations) for p in plans)
    cached_count = sum(1 for r in client.usage_log if r.cached)
    live_ok = sum(1 for r in client.usage_log if r.success and not r.cached and not r.is_mock)
    print(
        f"MarketIQ AI: generated {len(plans)} campaign plans -> {OUTPUT_CSV_PATH} "
        f"(provider={client.config.provider}, model={client.config.model}, "
        f"live_ok={live_ok}, cached={cached_count}, total_records={len(client.usage_log)}, "
        f"constraint_violations={total_violations})"
    )
    return 0 if total_violations == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
