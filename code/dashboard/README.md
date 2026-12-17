# MarketIQ AI Dashboard

The dashboard is a React + TypeScript + Vite client for the local MarketIQ API.

## Development

From the repository root:

```bash
python code/marketiq/api.py
cd code/dashboard
npm install
npm run dev
```

The Vite development server proxies `/api` requests to `http://127.0.0.1:8000`. Run `npm run build` for a production build.

## Views

- Executive overview and budget utilization
- Campaign intelligence and case search
- Budget optimizer with candidate-level constraints
- Creative recommendations and A/B comparisons
- Evidence explorer with source references
- Agent activity and token usage
- Independent evaluation results
