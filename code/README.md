# MarketIQ AI — Solution Documentation

MarketIQ AI is a constraint-aware marketing intelligence agent. It retrieves request-scoped evidence from local SQLite databases and campaign briefs, enforces `as_of` temporal cutoffs and snapshot supersession rules, computes deterministic primary and secondary metrics, analyzes A/B comparisons and video segment opportunities, optimizes budget allocations under scope and ad-level caps, validates every hard constraint independently, and optionally synthesizes rationales through a configurable LLM provider.

## Architecture

- `code/main.py` — Main batch entry point (`python code/main.py`), generating `output.csv` at the repository root.
- `code/marketiq/config.py` — Paths and `.env` / environment-based `LLMConfig`.
- `code/marketiq/models.py` — Typed domain dataclasses.
- `code/marketiq/retrieval.py` — `DatasetStore` and `retrieve_case_evidence` with strict temporal filtering and snapshot supersession.
- `code/marketiq/metrics.py` — Deterministic calculation of primary, secondary, and value metrics.
- `code/marketiq/creative.py` — A/B comparison pooling and video segment CTA analysis.
- `code/marketiq/optimizer.py` — Efficiency-ranked budget allocator and hard-constraint verifier.
- `code/marketiq/llm_provider.py` — Configurable providers with bounded retries, JSON validation, and token accounting.
- `code/marketiq/serializer.py` — Canonical UTF-8 CSV and compact JSON serialization.
- `code/marketiq/pipeline.py` — End-to-end single-case and batch orchestration.
- `code/marketiq/api.py` — HTTP API for the dashboard.
- `code/evaluation/main.py` — Independent evaluator and report generator.
- `code/tests/test_marketiq.py` — Unit, integration, and regression tests.
- `code/dashboard/` — React + TypeScript + Vite dashboard.

## Setup & Reproduction

```bash
pip install -r code/requirements.txt
cp .env.example .env
python code/main.py
python code/evaluation/main.py
python -m unittest discover -s code/tests -v
```

Leave API keys unset to use the deterministic fallback. For quota-safe live runs, `--resume` reuses successful cached rationales and `--limit N` bounds new calls:

```bash
python code/main.py --resume --limit 50
```

## Dashboard

```bash
python code/marketiq/api.py
cd code/dashboard
npm install
npm run dev
```

The backend serves overview, case detail, activity, and evaluation data under `/api`.

## Design notes

All retrieval, metric arithmetic, optimization, and validation are deterministic. LLMs are optional and affect rationale wording only. The evaluator independently re-retrieves evidence, recomputes metrics, checks allocation constraints, verifies temporal cutoff compliance, and writes the evaluation and usage reports.
