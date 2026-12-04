# LedgerLens

Bank-statement intelligence for Indian users. Upload a CSV or PDF statement and LedgerLens parses it, sorts every transaction into one of 7 categories, flags unusual charges with a plain-English reason, and shows it all on an interactive dashboard. Category fixes you make feed back into the model.

**Status:** finished local MVP. Everything runs on your machine (Supabase in Docker, FastAPI, Next.js). Cloud deployment is documented in [DEPLOY.md](DEPLOY.md) but not live.

## Key features

- **Statement parsing:** Indian bank CSV and PDF statements, including password-protected PDFs, plus UPI, NEFT, RTGS, IMPS, ACH, ATM, card and cheque narrations. Each row gets a date, raw narration, clean merchant name, payment mode, debit/credit, amount and balance. Overlapping statements don't create duplicates, and the same file can't be imported twice.
- **Auto-categorisation (ML):** TF-IDF (words + character n-grams) feeding a calibrated LinearSVC. It predicts 7 categories with a 0–1 confidence: Food & Dining, Travel & Commute, Shopping, Bills & Utilities, Transfers & UPI, Salary & Income, Subscriptions.
- **Anomaly detection:** same-day duplicate charges, and spending spikes found by a per-user Isolation Forest (z-score below 20 debits). A spike is flagged only if it's at least 3x your median for that category, so one big purchase can't hide itself. Recurring payments are never flagged as spikes.
- **Active-learning corrections:** a review queue shows every row the model is under 65% sure about. Press 1–7 to pick a category, Enter to accept the guess, S to skip. Each correction is kept next to the model's original guess. An admin can retrain on everyone's corrections, and the new model replaces the old one only if it scores at least as well.
- **Analytics dashboard:** income, spend, net savings and flagged count in INR (`en-IN` grouping), plus monthly spend by category (click a bar to filter) and income vs spend. A transactions table has search and filters kept in the URL and inline category editing. Uploads are two-step: parse and preview first, then **Confirm & import**.

## Architecture

```mermaid
flowchart LR
    B([Browser]) --> W["Next.js 16 web app<br/>React 19 · Tailwind 4 · Recharts<br/>localhost:3000"]
    W -- "email + password sign-in" --> AUTH
    W -- "REST, Authorization: Bearer JWT" --> API["FastAPI · localhost:8000<br/>parser · TF-IDF + LinearSVC · Isolation Forest"]
    API -- "verify JWT locally (JWKS, cached)" --> AUTH
    API -- "every query runs as the signed-in user" --> PG
    API -. "cloud only: signed model file" .-> ST
    subgraph SB ["Supabase (local: npx supabase start)"]
        AUTH["Auth<br/>issues the JWT"]
        PG[("PostgreSQL<br/>RLS on every table<br/>column grant: only user_corrected_category is writable<br/>import_statement() saves a statement atomically")]
        ST[("Storage<br/>private models bucket")]
    end
```

The browser only talks to Supabase to sign in; all data goes through the API. The API holds just the public anon key and forwards the user's own token, so Postgres row-level security decides what every query can see. There is no service-role key anywhere in `api/` or `web/`, so a bug in the API can't leak another user's data. `supabase/tests/rls_test.sql` and `api/tests/test_integration.py` prove the isolation.

Other protections in the API:
- CORS limited to exact origins (`ALLOWED_ORIGINS`)
- per-user rate limits (10 statement calls and 30 predict calls a minute)
- request bodies capped at 5 MB while they stream in
- `nosniff` / `DENY` / `strict-origin-when-cross-origin` headers

```
api/        FastAPI: parser, ML (app/ml/), routes, tests
web/        Next.js 16 + TypeScript + Tailwind: dashboard, upload, transactions table
ml/         synthetic statement generator (ground-truth labels for tests)
supabase/   migrations (schema, RLS, grants, import function, storage bucket) and pgTAP tests
.github/    CI: API tests + lint, web lint + build, database tests + API end-to-end tests
DEPLOY.md   cloud deployment guide (Supabase Cloud + Render + Vercel)
```

## ML evaluation

All training data is synthetic (no real statements): 770 narrations, 110 per category, covering brand names, legal names (`BUNDL TECHNOLOGIES` is Swiggy), run-together IDs, VPAs, and UPI/POS/ACH/BBPS/NEFT formats.

**The honest number is 0.66.** Training compares Logistic Regression with a calibrated LinearSVC using 4-fold cross-validation **grouped by merchant**, so every test merchant is one the model never saw. LinearSVC wins (0.660 vs 0.641) and is the model kept.

| Category | F1 on unseen merchants |
|---|---|
| Salary & Income | 1.00 |
| Transfers & UPI | 0.93 |
| Subscriptions | 0.78 |
| Bills & Utilities | 0.74 |
| Food & Dining | 0.50 |
| Travel & Commute | 0.35 |
| Shopping | 0.32 |
| **Macro F1** | **0.66** |

**The same model scores 0.95 on a random split.** That number is inflated: a random split puts the same merchant in both train and test, so it measures memory, not generalisation. The weak spot is unfamiliar brand names, where the name alone doesn't say whether `CROMA` is food or shopping. That's exactly what the review queue and retraining are for.

| On the 150-row demo statement | Result |
|---|---|
| Rows parsed | 150 / 150 |
| Categories correct (merchants the model knows) | 149 / 150 |
| Planted anomalies found | **5 / 5, 0 false alarms** |

`api/tests/test_ml.py` asserts the anomaly result exactly and the categories at 145 or better. Re-run the evaluation with `python -m app.ml.train_categorizer` from `api/` (about 5 s); it prints the full report. The API trains this model at startup if no model file exists, so a fresh checkout needs no extra step.

## Run it locally

You need:
- **Docker Desktop**, running
- **Python 3.13+** (CI uses 3.13; also tested on 3.14)
- **Node.js 20.9+** (CI uses 22)
- **Git**

The first `npx supabase start` downloads the Docker images, which takes a few minutes.

### Windows (PowerShell or Command Prompt)

These commands call the virtualenv's Python directly, so they work without activating it. That matters because PowerShell's default policy blocks `Activate.ps1`.

**1. Get the code and start Supabase** (from any folder):

```powershell
git clone https://github.com/rishipradeep-stack/ledgerlens.git
```
```powershell
cd ledgerlens
```
```powershell
npx supabase start
```
```powershell
npx supabase test db
```
```powershell
npx supabase status -o env
```

The last command prints `ANON_KEY="..."`. Copy that value; steps 2 and 3 need it. (`start` applies all migrations. Later, after pulling new migrations, run `npx supabase db reset`, which wipes local data.)

**2. API** (from `ledgerlens`):

```powershell
cd api
```
```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```
```powershell
copy .env.example .env
```
```powershell
notepad .env
```

In `.env`, set `SUPABASE_ANON_KEY=` to the `ANON_KEY` value and save. Then:

```powershell
.venv\Scripts\python -m pytest -q
```
```powershell
.venv\Scripts\python -m ruff check .
```
```powershell
.venv\Scripts\python -m uvicorn app.main:app --reload
```

The API runs at http://localhost:8000 (interactive docs at http://localhost:8000/docs). Leave it running.

**3. Web** (a second terminal, from `ledgerlens`):

```powershell
cd web
```
```powershell
copy .env.example .env.local
```
```powershell
notepad .env.local
```

In `.env.local`, set `NEXT_PUBLIC_SUPABASE_ANON_KEY=` to the same `ANON_KEY` and save. Then:

```powershell
npm ci
```
```powershell
npm run dev
```

Open http://localhost:3000.

### macOS / Linux

```bash
git clone https://github.com/rishipradeep-stack/ledgerlens.git
cd ledgerlens
npx supabase start
npx supabase test db
npx supabase status -o env        # copy ANON_KEY
```

```bash
cd api
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env              # set SUPABASE_ANON_KEY to ANON_KEY
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python -m uvicorn app.main:app --reload
```

In a second terminal, from `ledgerlens`:

```bash
cd web
cp .env.example .env.local        # set NEXT_PUBLIC_SUPABASE_ANON_KEY to the same ANON_KEY
npm ci
npm run dev
```

Prefer an activated venv? Run `source .venv/bin/activate` (macOS/Linux) or `.venv\Scripts\activate` (Command Prompt), then use plain `pip`, `pytest` and `uvicorn app.main:app --reload`.

### Use it

1. Open http://localhost:3000 and choose **Create account**. Local sign-ups need no email confirmation.
2. On the empty dashboard, click **Load demo statement** (150 rows, 5 planted anomalies), or drop your own CSV/PDF.
3. To make yourself admin for retraining, open Studio (http://127.0.0.1:44323) → **SQL Editor** and run the snippet below, then sign out and back in:

   ```sql
   update auth.users set raw_app_meta_data = raw_app_meta_data || '{"role": "admin"}' where email = 'you@example.com';
   ```

**To try the API in Swagger without the web app:**
1. From `api/`, run `.venv\Scripts\python scripts\dev_token.py` (macOS/Linux: `.venv/bin/python scripts/dev_token.py`). It prints an access token for a local test user; add `other` to the command for a second user.
2. Open http://localhost:8000/docs → **Authorize** → paste the token.

### All checks (what CI runs)

| Suite | Command | Covers |
|---|---|---|
| Database | `npx supabase test db` | RLS isolation, atomic and deduplicated imports, model-bucket permissions (29 pgTAP checks) |
| API | `.venv\Scripts\python -m pytest -q` (from `api/`) | parser, ML, anomalies, retrain guardrail, CORS, rate limits, body cap, end-to-end tests against local Supabase |
| API lint | `.venv\Scripts\python -m ruff check .` | |
| Web | `npm run lint`, `npx tsc --noEmit`, `npm run build` (from `web/`) | |

The admin-retraining end-to-end test needs `SUPABASE_SERVICE_ROLE_KEY` set to `SERVICE_ROLE_KEY` from `npx supabase status -o env`, and is skipped otherwise. That key is for tests only; the API never reads it.

To regenerate the synthetic sample statement and its ground-truth labels (writes `ml/data/`, which git ignores):

```bash
python ml/generate_sample.py
```

## API reference

All routes except `/health` need `Authorization: Bearer <Supabase access token>`. Interactive docs: http://localhost:8000/docs.

| Method | Path | Access | What it does |
|---|---|---|---|
| `GET`, `HEAD` | `/health` | public | Liveness check: `{"status": "ok"}` |
| `POST` | `/api/parse-statement` | user, 10/min* | Parses a CSV/PDF (multipart `file`, optional `password`, max 5 MB) and returns the rows and warnings. **Saves nothing** (the preview step) |
| `POST` | `/api/statements/upload` | user, 10/min* | Parses, categorises, flags anomalies, and saves the statement and its transactions in one transaction (optional `bank_name`). `409` if the same file was already imported |
| `POST` | `/api/demo/seed` | user | Loads the 150-row demo statement with 5 planted anomalies. `409` if already loaded |
| `GET` | `/api/transactions` | user | Your transactions, newest first, as `{items, total, limit, offset}`. Filters: `limit`, `offset`, `category`, `txn_type`, `is_anomaly`, `start_date`, `end_date`, `search` |
| `PATCH` | `/api/transactions/{txn_id}/category` | user | Body `{"category": "Food & Dining"}`. Stored as `user_corrected_category`; the model's guess is kept for retraining |
| `POST` | `/api/ml/predict` | user, 30/min | Categorises up to 100 narrations (`{"transactions": [{"raw_narration": "...", "txn_type": "DEBIT"}]}`) without saving |
| `GET` | `/api/ml/model` | user | The current model: kind, macro F1, training rows, feedback rows, trained at |
| `POST` | `/api/ml/retrain-from-feedback` | **admin** | Retrains on synthetic data plus every user's corrections. Promotes the new model only if its macro F1 doesn't drop (`?force=true` overrides); before/after scores are logged |

\* `parse-statement` and `statements/upload` share one budget of 10 calls a minute per user, because a normal upload uses both. Going over returns `429` with `Retry-After`.

## Deploying to the cloud (later)

[DEPLOY.md](DEPLOY.md) walks through a free-tier deployment:
- **Supabase Cloud**: CLI v3 `db push --remote`, auth URLs, the admin role
- **Render** for the API ([`render.yaml`](render.yaml), keep-alive, optional model persistence in Storage)
- **Vercel** for the web app (Root Directory `web`, preview deployments)
- a cloud smoke-test checklist

## Known limits

- Unfamiliar merchant names are the main source of wrong categories (see the 0.66 above); corrections plus retraining are the fix.
- Rate-limit counters live in the API process: fine for one instance, but they reset on restart.
- Retraining reads at most 1,000 feedback rows (Supabase's default page size).
