# LedgerLens

Bank-transaction intelligence for Indian users: parse statements and SMS alerts, auto-categorise spends, flag anomalies and forgotten subscriptions.

> Status: week 1 scaffold. Live URL, demo video, architecture diagram and eval results get added here as they exist.

## Repo layout

```
web/        Next.js + TypeScript + Tailwind (frontend)
api/        FastAPI (parsing, ML inference, business logic)
ml/         data generation, notebooks, training scripts
supabase/   Postgres migrations, row-level security, database tests
.github/    CI: API tests, web lint + build, database RLS tests
```

## How data access works

The browser signs in with Supabase Auth and sends its access token to the API. The API forwards that token to Postgres, where **row-level security** guarantees each user only sees their own rows. The API never uses the service-role key, so a bug in it can't leak another user's data. `supabase/tests/rls_test.sql` proves this.

## Run it locally

Needs: Node 20+, Python 3.12+, Docker Desktop (running).

```bash
# 1. database + auth (first run downloads Docker images)
npx supabase start          # prints the API URL and publishable/anon key
npx supabase test db        # RLS tests

# 2. API
cd api
python -m venv .venv
.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # paste the key from `npx supabase status`
uvicorn app.main:app --reload --env-file .env
python -m pytest -q

# 3. web (new terminal)
cd web
cp .env.example .env.local  # same key
npm install
npm run dev                 # http://localhost:3000
```

Synthetic statement + ground-truth labels (never use other people's real statements):

```bash
python ml/generate_sample.py   # ml/data/sample_statement.csv + sample_labels.csv, 150 rows, 5 anomalies
```

Try the parser: start the API, open http://localhost:8000/docs, pick `POST /api/parse-statement`, **Try it out**, upload `ml/data/sample_statement.csv` (or a CSV/PDF statement, with its password if it has one).

| Parser on the 150-row sample | Result |
|---|---|
| Rows parsed (CSV and PDF) | 150 / 150 |
| Payment mode correct | 150 / 150 |
| Merchant name exact | 147 / 150 (misses: truncated names like `APOLLO PHA`, city suffixes; fixed by week 2 normalisation) |

## Roadmap

| Week | Goal |
|---|---|
| 1 | Auth, schema, RLS + tests, upload flow |
| 2 | PDF/SMS parsers, merchant normalisation, dedupe |
| 3 | Label 1,500 transactions; TF-IDF + LogReg baseline |
| 4 | Fine-tune MiniLM, export to ONNX |
| 5 | Rules → model → LLM cascade, correction loop |
| 6 | Anomaly + subscription detection |
| 7 | Text-to-SQL with guardrails |
| 8 | Dashboard polish, deploy, demo video |
