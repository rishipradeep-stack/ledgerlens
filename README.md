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

The browser signs in with Supabase Auth and sends its access token to the API. `api/app/auth.py` checks the token's signature locally against Supabase's public keys (JWKS, cached, so no network call per request), then every query runs **as that user**, so Postgres **row-level security** guarantees each user only sees their own rows. The API never holds the service-role key, so a bug in it can't leak another user's data. `supabase/tests/rls_test.sql` and `api/tests/test_integration.py` prove this.

| Table | Holds |
|---|---|
| `statements` | one row per uploaded file: name, bank, totals, file hash (the same file can't be imported twice) |
| `transactions` | parsed rows; `category` = model's guess, `user_corrected_category` = the user's fix, `effective_category` = what's shown |
| `categories` | the 7 categories the model predicts |

A statement and its transactions are saved by one Postgres function (`import_statement`), so an upload is all-or-nothing. Overlapping statements don't create duplicates: each transaction has a `dedupe_hash` (date, narration, amount, type, balance). When a statement has no balance column, the row's position among identical rows in that file (1st, 2nd...) takes the balance's place, so two real same-day charges are both kept.

## Run it locally

Needs: Node 20+, Python 3.12+, Docker Desktop (running).

Windows (PowerShell), from the repository folder:

```powershell
# 1. database + auth (first run downloads Docker images)
npx supabase start              # prints the API URL and anon key
npx supabase db reset           # applies supabase/migrations (re-run after schema changes)
npx supabase test db            # database tests

# 2. API
cd api
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env          # paste ANON_KEY from `npx supabase status`
python -m pytest -q             # end-to-end tests run too while Supabase is up
ruff check .                    # lint
uvicorn app.main:app --reload   # http://localhost:8000/docs (keeps running)

# 3. web (second terminal, from the repository folder)
cd web
copy .env.example .env.local    # same key
npm install
npm run dev                     # http://localhost:3000
```

macOS / Linux: the same, except

```bash
python3 -m venv .venv
source .venv/bin/activate
cp .env.example .env            # in api/
cp .env.example .env.local      # in web/
```

The admin retraining test needs the service key in the environment, for tests only (the API never uses it): set `SUPABASE_SERVICE_ROLE_KEY` to `SERVICE_ROLE_KEY` from `npx supabase status -o env`, or that one test is skipped.

## Web app

Open http://localhost:3000, sign in (or create an account), and the dashboard at `/dashboard` has:

- **Empty state:** one click loads the 150-row demo statement, or drop your own CSV/PDF.
- **Two-step upload:** the file is parsed for a preview (rows, payment modes, money in/out, unreadable rows) and saved only after **Confirm & import**.
- **Summary and charts:** income, spend, net savings and flagged count in INR (`en-IN` grouping); monthly spend by category (click a bar or legend entry to filter the table) and income vs spend by month.
- **Flagged transactions** with the detector's reason, and a **review queue** of rows the model is under 65% sure about: press 1-7 to pick a category, Enter to accept the guess, S to skip.
- **Transactions table:** search, category, direction and flagged-only filters plus the page number live in the URL, so back/forward and shared links keep them; change a category inline (saved at once, rolled back if the API refuses).

Code: `web/lib/api.ts` (typed API client; adds the Supabase token and turns 401/409/413/416/422 into readable errors), `web/components/{dashboard,upload,transactions}/`.

Synthetic statement + ground-truth labels (never use other people's real statements):

```bash
python ml/generate_sample.py   # ml/data/sample_statement.csv + sample_labels.csv, 150 rows, 5 anomalies
```

Try the API in Swagger:

1. `cd api` then `python scripts/dev_token.py` prints an access token for a local test user.
2. Open http://localhost:8000/docs, click **Authorize**, paste the token.
3. `POST /api/demo/seed` loads 150 demo transactions into your account, already categorised, with 5 anomalies flagged.
4. `GET /api/transactions` with `limit`, `offset`, `category`, `txn_type`, `is_anomaly`, `start_date`, `end_date`, `search`.
5. `PATCH /api/transactions/{id}/category` with `{"category": "Food & Dining"}`.
6. `POST /api/statements/upload` for your own CSV/PDF (`POST /api/parse-statement` previews without saving).

`python scripts/dev_token.py other` gives a second user, to see that they can't read the first one's data.

## ML: categorisation and anomalies

```bash
cd api
python -m app.ml.train_categorizer   # ~5 s on a laptop CPU; prints the evaluation report
```

The API loads the model when it starts (training it first, about 5 s, if no model file exists), so a fresh deploy needs no extra step and the first request never waits for training.

| Part | How | Why |
|---|---|---|
| Training data | 770 synthetic narrations, 110 per category (`app/ml/training_data.py`): brands, legal names (`BUNDL TECHNOLOGIES` = Swiggy), run-together IDs, VPAs, UPI/POS/ACH/BBPS/NEFT formats | balanced classes; no real personal data |
| Features | TF-IDF on words + `char_wb` 2–5 character n-grams; digits replaced by `0`; `DEBIT`/`CREDIT` added to the text | character pieces match `SWIGGYINSTAMART`, truncated `APOLLO PHA`, `zomato.order@hdfcbank`; reference numbers are noise |
| Model | Logistic Regression vs calibrated LinearSVC, the better macro F1 is kept | linear models on sparse text are fast, small and CPU-only; calibration gives a real 0–1 confidence |
| Evaluation | 4-fold cross-validation **grouped by merchant** | a random split puts the same merchant in train and test and scores ~0.95; merchant-grouped is the honest number |
| Anomalies | duplicate same-day charges; spikes via Isolation Forest (20+ debits) or z-score (fewer), only if ≥3x the user's median for that category; recurring payments skipped | per-user baselines; median so one outlier can't hide itself; every flag has a readable reason |
| Retraining | `POST /api/ml/retrain-from-feedback` (admin only) adds every user's category corrections, and replaces the model only if macro F1 is at least as high (`?force=true` overrides; the before/after F1 is logged) | one shared model: an open endpoint could be poisoned with wrong labels |

| Result | Score |
|---|---|
| Macro F1, merchants never seen in training (grouped CV) | 0.66 (Salary 1.00, Transfers 0.93, Subscriptions 0.78, Bills 0.74, Food 0.50, Travel 0.35, Shopping 0.32) |
| Same model, random split (inflated) | 0.95 |
| Demo statement categories | 149 / 150 |
| Demo statement anomalies | 5 / 5 found, 0 false alarms |

Unknown brand names (is `CROMA` food or shopping?) are the weak spot: the name alone doesn't say. That's what the week-5 LLM fallback for low-confidence rows is for.

Try it in Swagger: `POST /api/ml/predict`, `GET /api/ml/model`. To make yourself admin for retraining, run this in Studio (http://127.0.0.1:44323, SQL editor), then get a fresh token:

```sql
update auth.users set raw_app_meta_data = raw_app_meta_data || '{"role": "admin"}' where email = 'dev@ledgerlens.test';
```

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
