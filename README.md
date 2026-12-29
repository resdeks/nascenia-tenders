# TendersAPI extractor (FastAPI)

Thin wrapper around `POST https://api.tendersapi.com/v1/tenders`
(docs: https://www.tendersapi.com/docs/api). Key is read from `.env`
(`API=...` in your current `.env`; `TENDERSAPI_API_KEY`/`API_KEY` also accepted).

## Run

```powershell
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

- UI: http://127.0.0.1:8000/  ·  Swagger: http://127.0.0.1:8000/docs  ·  Health: `/health`

## Endpoints

| Route | Purpose |
|---|---|
| `POST /api/tenders` | One search, JSON body pass-through (see fields below) |
| `GET /api/tenders?keyword=software&country=US,IN&rows=25` | Same, browser/curl-friendly |
| `POST /api/tenders/export` | Bulk download file (paginate + optional `contains` post-filter) |
| `GET /api/tenders/download?keyword=...&pages=5&out=csv` | Bulk download via GET (`csv`/`json`/`xlsx`) |
| `POST /api/tenders/new` | Incremental: only tenders since `next_tender_timestamp` |

Search body (exactly one mode, or none = latest tenders of all countries):

```json
{ "keyword": "software", "country_iso": ["IN","US"], "format": "summary",
  "from": "01-01-2026", "to": "30-06-2026", "page": 1, "rows": 10,
  "orderby": "id", "sortby": "desc", "next_tender_timestamp": "" }
```

Modes: `id: [149321930]` (only `id`+`format` used) · `query_id: "aB3dE5fG7h"` (10 chars)
· `keyword` (exact phrase) · `ai_query` (natural language, slow: 6–10s, timeout set to 60s).
Dates are `DD-MM-YYYY`; `rows` max 500; sorting: `id|publish_date|closing_date`, `asc|desc`.

Export body adds: `pages` (max pages), `format_out` (`csv|json|xlsx`), `contains` (local substring filter),
and optional `closing_days: 10` (same on `GET /download`) — keeps only `today ≤ closing_date ≤ today+N`.

### Presets (prefilled in the UI at `/`)

`tech` = ERP, software development, app development, AI development, custom software
development, SaaS development, mobile app development, web development, ERP implementation,
application development. Upstream can't filter by closing date, so results are filtered
locally: **target countries only** (Bangladesh + South Asia + Oceania + Africa, `target=true`),
**closing within 10 days, not expired**, **est. value ≤ $300k turnover** (`max_value_usd`, rough FX),
deduped by id — and only the **best 5** (`limit=5`, within-turnover + soonest closing first)
are returned/shown, each with `resources` links (notice document, additional documents,
purchaser website) and `est_value_usd`/`within_turnover`. The UI adds a per-row Download button.
⚠️ One paid search per term per page — keep `pages`/`rows` low.

```powershell
# JSON
curl "http://127.0.0.1:8000/api/tenders/preset?preset=tech&days=10&pages=2&rows=100"
curl -X POST http://127.0.0.1:8000/api/tenders/preset -H "Content-Type: application/json" -d '{"preset":"tech","days":10,"terms":["ERP","SaaS development"],"pages":1,"rows":50}'
# CSV / XLSX download
curl -OJ "http://127.0.0.1:8000/api/tenders/preset?preset=tech&days=10&out=csv"
curl http://127.0.0.1:8000/api/presets   # list presets + current window
```

## CLI (no server needed)

```powershell
python cli.py --keyword "road construction" --format details --pages 5 -o road.csv
python cli.py --ai "medical equipment tenders in usa" --out json -o med.json
python cli.py --ids 149321930,6541456120 --out xlsx -o byid.xlsx
python cli.py --keyword software --country US,IN --from 01-01-2026 --to 30-06-2026 --pages 3 -o out.csv
# Incremental polling — timestamp saved in state.json, one --state-key per search:
python cli.py --keyword software --incremental --state-key software -o new.csv
```

## Notes

- Every valid search costs credits (even `data: []`); errors (400/401/403/500) don't.
- `429`/5xx are retried twice with backoff. Upstream errors pass through unchanged.
- Incremental: keep paging with the *same* timestamp while `has_more` is true;
  only save the returned `next_tender_timestamp` when it becomes false.
