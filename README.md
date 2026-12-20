# MarketIQ AI

Evidence-backed campaign budget intelligence for marketing teams.

[![CI](https://github.com/yaaz-offc/marketiq-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/yaaz-offc/marketiq-ai/actions/workflows/ci.yml)

MarketIQ AI turns campaign history, creative metadata, A/B tests, scope limits, and reporting snapshots into defensible allocation plans. It is deterministic by default, respects each request's `as_of` cutoff, and can optionally use an LLM only to improve rationale wording. Allocation, metrics, evidence retrieval, and constraint validation remain deterministic.

## What it does

- Retrieves only evidence available at the decision date, including snapshot supersession and future ad-limit handling.
- Computes cost per outcome, net value, maximum confirmed outcomes, and secondary-metric compliance.
- Allocates budget across eligible ads and placements under scope caps, ad limits, deadlines, and whole-budget rules.
- Analyzes completed A/B comparisons and proposes bounded future tests when evidence is incomplete.
- Produces cited JSON plans for 500 requests and independently validates every hard constraint.
- Includes a seven-view React dashboard for campaign search, budget decisions, creative evidence, agent activity, and evaluation results.

## Architecture

```text
CSV requests + SQLite evidence + campaign briefs
                    |
              DatasetStore
                    |
       metrics / creative / optimizer
                    |
       deterministic plan + evidence refs
                    |
       optional LLM rationale synthesis
                    |
           CSV serializer + evaluator
                    |
              HTTP API + dashboard
```

The Python implementation lives in [`code/marketiq`](code/marketiq). The public entry point is [`code/main.py`](code/main.py), the independent evaluator is [`code/evaluation/main.py`](code/evaluation/main.py), and the frontend is [`code/dashboard`](code/dashboard).

## Quick start

Requirements: Python 3.10+ and Node.js 18+ for the optional dashboard.

```bash
pip install -r code/requirements.txt
python code/main.py
python code/evaluation/main.py
python -m unittest discover -s code/tests -v
```

The pipeline writes `output.csv` at the repository root and runs without API keys using the deterministic fallback. To enable optional rationale synthesis, copy `.env.example` to `.env` and configure one provider; never commit `.env`.

For repeatable, quota-safe runs, `--resume` reuses successful cached rationales and `--limit N` bounds new live calls:

```bash
python code/main.py --resume --limit 50
```

## Dashboard

Run the backend and frontend in separate terminals:

```bash
python code/marketiq/api.py
cd code/dashboard
npm install
npm run dev
```

Open the Vite URL shown in the terminal. The API exposes health, overview, case search/detail, activity, and evaluation endpoints under `/api`.

## Validation

The solution includes regression coverage for temporal cutoffs, pending reports, ineligible and uncapped scopes, signed ad-limit contributions, snapshot supersession, secondary metrics, A/B comparisons, LLM fallback and retry behavior, CSV schema, and dashboard API responses. The latest validated run produced 500/500 evaluator passes and 17/17 test passes.

GitHub Actions runs the full offline test suite on every push and pull request to `main` (`.github/workflows/ci.yml`). The suite needs only `httpx` and no API keys. One LLM test is skipped when no provider key is present; the rest run fully offline.

## Repository layout

| Path | Purpose |
| --- | --- |
| `code/marketiq/` | Retrieval, metrics, creative analysis, optimizer, pipeline, API, and serialization |
| `code/tests/` | Unit, integration, and regression tests |
| `code/dashboard/` | React + TypeScript + Vite dashboard |
| `code/evaluation/` | Independent evaluator and generated reports |
| `dataset/` | Evidence databases, briefs, creative assets, and requests |
