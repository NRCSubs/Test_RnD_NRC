# Small-cap stock screener: data foundation (step 1)

Collects everything the screens need for every Indian listed company under ₹25,000 Cr market cap.

| Data | Source | Refresh |
|---|---|---|
| Universe (all companies under the market cap limit) | Screener.in query, your login | Nightly |
| Daily OHLCV, 10 years, plus Nifty 500 benchmark | Kite Connect historical API | Nightly, incremental |
| Headline ratios, P&L, balance sheet, cash flow, ratios, quarterly results, shareholding | Screener.in company pages | Rotating batch each night (about 700 companies, so the full list cycles weekly) |
| Latest 2 annual reports, latest 4 concall transcripts (text) | Links on Screener, PDFs from BSE | Nightly, only new ones |

Weekly bars are derived from daily bars (`to_weekly`), so the weekly volume rule needs no extra data.

## Layout
- `screener/db.py`: schema (companies, prices_daily, top_ratios, financials, documents, settings, job_runs)
- `screener/sources/screener_in.py`: login, query pages, company page parser
- `screener/sources/kite.py`: instrument mapping (NSE first, BSE scrip code fallback), history, weekly resample
- `screener/sources/documents.py`: PDF download and text extraction
- `screener/pipeline.py`: the refresh steps
- `jobs/nightly.py`: runs the steps and logs each into `job_runs`
- `.github/workflows/nightly.yml`: hosted schedule

## Hosting
1. Create a free Postgres database (Neon or Supabase) and copy its URL.
2. In the GitHub repo, add these secrets: `DATABASE_URL` (as `postgresql+psycopg://...`), `KITE_API_KEY`, `KITE_API_SECRET`, `KITE_ACCESS_TOKEN`, `SCREENER_USERNAME`, `SCREENER_PASSWORD`.
3. First run: Actions, "Nightly data refresh", Run workflow with batch `5000` to backfill every company once. It takes several hours because Screener requests are spaced 3 seconds apart.

## Kite login
Kite access tokens expire every morning. Zerodha requires a person to log in each day, so this does not automate the login. Step 4's dashboard will have a "Connect Kite" button that stores the day's token in the `settings` table. Until then, set `KITE_ACCESS_TOKEN` by hand or use `exchange_access_token()`.

## Local run
```
pip install -r requirements.txt
cp .env.example .env   # fill in, then export the variables
python -m jobs.nightly --steps universe,fundamentals --batch 20
python -m pytest
```

## Dashboard (step 4)
`app/dashboard.py` is a Streamlit app: pick technical, fundamental and book screens, combine them with
AND/OR, add custom conditions, toggle cleanup rules, sort, save screens, and open a stock card (price
vs 50/200 EMA and relative strength, every screen it passes, AI judgement with quotes).

Deploy on Streamlit Community Cloud: New app → this repo, branch `main`, file `app/dashboard.py`,
Python 3.12. Add secrets `DATABASE_URL`, `APP_PASSWORD`, `KITE_API_KEY`, `KITE_API_SECRET`, and set
the app to private. Then set the Kite app's redirect URL to the dashboard URL so "Connect Kite" saves
each day's token automatically.
