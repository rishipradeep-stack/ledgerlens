# LedgerLens

Bank-statement intelligence for Indian users. Upload a CSV or PDF statement and LedgerLens parses it, sorts every transaction into one of 7 categories, flags unusual charges with a plain-English reason, and shows it all on an interactive dashboard. Category fixes you make feed back into the model.

**Status:** finished local MVP. Everything runs on your machine (Supabase in Docker, FastAPI, Next.js). Cloud deployment is documented in [DEPLOY.md](DEPLOY.md) but not live.

## Key features

- **Statement parsing:** Indian bank CSV and PDF statements, including password-protected PDFs, plus UPI, NEFT, RTGS, IMPS, ACH, ATM, card and cheque narrations. Each row gets a date, raw narration, clean merchant name, payment mode, debit/credit, amount and balance. Overlapping statements don't create duplicates, and the same file can't be imported twice.
- **Bank SMS import:** paste debit/credit alerts from HDFC, SBI, ICICI, Axis and similar banks (one per line or separated by blank lines, up to 200). Each becomes a statement-style row ([`api/app/sms_parser.py`](api/app/sms_parser.py)) and goes through the same preview, categoriser and anomaly checks as a file. OTPs and offers are skipped with a warning, never guessed. Pasting the same alerts twice is refused; overlapping pastes skip what's already saved.
- **Merchant normalization:** about 60 Indian brands are recognised from their legal or parent names and from truncated UPI strings, so `BUNDL TECHNOLOGIES` becomes Swiggy, `ETERNAL LTD` and `ZOMATOPAY` become Zomato, and `APOLLO PHA` becomes Apollo Pharmacy ([`api/app/ml/normalizer.py`](api/app/ml/normalizer.py)).
- **Three-tier categorisation:** the 7 categories are Food & Dining, Travel & Commute, Shopping, Bills & Utilities, Transfers & UPI, Salary & Income and Subscriptions. Each row records which tier chose its category (`prediction_source`), and the table shows it as a Rule, ML or LLM pill.
  1. **Rules:** known brands (debits only) and exact keywords such as SALARY, RENT or ATM settle the category at 0.99 confidence.
  2. **ML:** for anything else, TF-IDF (words + character n-grams) feeding a calibrated LinearSVC gives a category with a 0–1 confidence.
  3. **Local LLM (optional):** guesses under 65% confidence go to a local Ollama model in batches of 20. The reply is constrained by a JSON schema to the 7 category names. If Ollama is off, slow or gives an odd answer, the ML guess stays.
- **Ask your money:** type a question ("Top 5 merchants by total spend") and a local Ollama model writes one SQL `SELECT`. The answer comes back as a number, a bar or pie chart, or a table, with a **Show Generated SQL** toggle. The model sees only the table layout and your question, never your rows, and the answer sentence is built from the query results, not written by the model. The query passes six guards before and while it runs:
  1. Python checks it with `sqlparse`.
  2. The database function `execute_readonly_user_query` checks it again, since anyone with a token can call that function directly. It allows one SELECT only, with no `;`, no comments and an allowlist of functions. The allowlist blocks `set_config()`, which could otherwise forge the JWT claims RLS relies on.
  3. An `EXPLAIN` plan check allows only the `transactions` and `statements` tables.
  4. A read-only transaction stops any write.
  5. A 3 s timeout stops slow queries.
  6. Results are capped at 100 rows.

  RLS still applies to every row, because the query runs as you.
- **Recurring subscriptions:** finds charges from the same merchant, within 10% of the same amount, billed on about the same date every month or year for 3+ charges. The dashboard card shows each one, its next expected date, and the total monthly and yearly cost. A double charge in one cycle doesn't hide a subscription; same-priced purchases on drifting dates don't count.
- **Anomaly detection:** same-day duplicate charges, and spending spikes found by a per-user Isolation Forest (z-score below 20 debits). A spike is flagged only if it's at least 3x your median for that category, so one big purchase can't hide itself. Recurring payments are never flagged as spikes.
- **Active-learning corrections:** a review queue shows every row the model is under 65% sure about. Press 1–7 to pick a category, Enter to accept the guess, S to skip. Each correction is kept next to the model's original guess. An admin can retrain on everyone's corrections, and the new model replaces the old one only if it scores at least as well.
- **Model transparency page (`/model`):** the honest score next to the flattering one (0.66 macro F1 on unseen merchants vs 0.95 on a random split), F1 per category, and how many of your transactions each tier (rule, ML, LLM) decided. Admins get a **Retrain from user corrections** button.
- **Delete my data (DPDP-ready):** **Delete my data** in the header, confirmed by typing DELETE, removes every statement and transaction you own, with your category corrections. It runs as you through `delete_my_data()`, so RLS limits it to your rows. Your sign-in stays. Users can't delete single transactions, so statement totals never go stale.
- **Analytics dashboard:** income, spend, net savings and flagged count in INR (`en-IN` grouping), plus monthly spend by category (click a bar to filter) and income vs spend. A transactions table has search and filters kept in the URL and inline category editing. Uploads are two-step: parse and preview first, then **Confirm & import**.

## Architecture

```mermaid
flowchart LR
    B([Browser]) --> W["Next.js 16 web app<br/>React 19 · Tailwind 4 · Recharts<br/>localhost:3000"]
    W -- "email + password sign-in" --> AUTH
    W -- "REST, Authorization: Bearer JWT" --> API["FastAPI · localhost:8000<br/>parser · rules → TF-IDF + LinearSVC → LLM<br/>Isolation Forest · subscriptions"]
    API -. "optional: unsure narrations, and SQL for Ask (schema + question only)" .-> OL["Ollama · localhost:11434<br/>OpenAI-compatible API"]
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

**Optional: local LLM tier.** Install [Ollama](https://ollama.com), run `ollama pull qwen3:8b` (or `llama3.2` on smaller machines), then set `OLLAMA_MODEL=qwen3:8b` in `api/.env` and restart the API. New imports send only the model's unsure rows to it, and the dashboard's ML/LLM pills show which tier chose each category. The same model powers **Ask your money**, which answers with a setup hint until `OLLAMA_MODEL` is set. Leave `OLLAMA_MODEL` empty to turn it off. `OLLAMA_BASE_URL` defaults to `http://localhost:11434/v1`. If you point it at another machine, narrations leave yours.

**To try the API in Swagger without the web app:**
1. From `api/`, run `.venv\Scripts\python scripts\dev_token.py` (macOS/Linux: `.venv/bin/python scripts/dev_token.py`). It prints an access token for a local test user; add `other` to the command for a second user.
2. Open http://localhost:8000/docs → **Authorize** → paste the token.

### All checks (what CI runs)

| Suite | Command | Covers |
|---|---|---|
| Database | `npx supabase test db` | RLS isolation, atomic and deduplicated imports, model-bucket permissions, prediction source, the Ask-your-money guardrails attacked directly, and delete-my-data isolation (59 pgTAP checks) |
| API | `.venv\Scripts\python -m pytest -q` (from `api/`) | parser, bank SMS parser (4 banks, skipped OTPs/offers, repeat pastes), delete-my-data, brand normalizer, rule/ML/LLM cascade (Ollama mocked, including offline), subscriptions, Ask-your-money SQL guard (destructive SQL blocked with 422, per-user isolation, 3 s timeout), anomalies, retrain guardrail, CORS, rate limits, body cap, end-to-end tests against local Supabase |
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
| `POST` | `/api/statements/parse-sms` | user, 10/min* | `{"text": "..."}` (pasted SMS alerts, max 50,000 characters) → the same rows and warnings as `parse-statement`. **Saves nothing** |
| `POST` | `/api/statements/import-sms` | user, 10/min* | `{"text": "...", "bank_name": null}` → saved like an upload. `409` if the same alerts were already imported, `422` if none is a debit/credit alert |
| `DELETE` | `/api/me/data` | user | Deletes all your statements and transactions, with your corrections → `{statements_deleted, transactions_deleted}`. Your account stays |
| `POST` | `/api/demo/seed` | user | Loads the 150-row demo statement with 5 planted anomalies. `409` if already loaded |
| `GET` | `/api/transactions` | user | Your transactions, newest first, as `{items, total, limit, offset}`. Filters: `limit`, `offset`, `category`, `txn_type`, `is_anomaly`, `start_date`, `end_date`, `search` |
| `PATCH` | `/api/transactions/{txn_id}/category` | user | Body `{"category": "Food & Dining"}`. Stored as `user_corrected_category`; the model's guess is kept for retraining |
| `POST` | `/api/ask` | user, 10/min | `{"question": "..."}` → `{question, answer, title, sql, chart_type, unit, rows}`. `chart_type` is `metric`, `bar_chart`, `pie_chart` or `table`; `rows` holds at most 100. Returns `422` with `{message, sql}` when the generated query is blocked, fails or takes over 3 s, and `503` when no local LLM is set up |
| `GET` | `/api/subscriptions` | user | Recurring charges in your debits, as `{subscriptions, monthly_total, annual_total, as_of}`. Each one has merchant, cadence, typical amount, monthly/annual cost, last and next expected charge |
| `POST` | `/api/ml/predict` | user, 30/min | Runs the 3-tier cascade on up to 100 narrations (`{"transactions": [{"raw_narration": "...", "txn_type": "DEBIT"}]}`) without saving. Each result has `category`, `confidence` (`null` for LLM answers) and `source` (`rule`, `ml` or `llm`) |
| `GET` | `/api/ml/model` | user | The current model: kind, macro F1 on unseen merchants, `random_split_f1` for comparison, `per_category_f1`, training rows, feedback rows, trained at |
| `POST` | `/api/ml/retrain-from-feedback` | **admin** | Retrains on synthetic data plus every user's corrections. Promotes the new model only if its macro F1 doesn't drop (`?force=true` overrides); before/after scores are logged |

\* `parse-statement`, `statements/upload` and the two SMS routes share one budget of 10 calls a minute per user, because a normal upload uses both. Going over returns `429` with `Retry-After`.

## Deploying to the cloud (later)

[DEPLOY.md](DEPLOY.md) walks through a free-tier deployment:
- **Supabase Cloud**: CLI v3 `db push --remote`, auth URLs, the admin role
- **Render** for the API ([`render.yaml`](render.yaml), keep-alive, optional model persistence in Storage)
- **Vercel** for the web app (Root Directory `web`, preview deployments)
- a cloud smoke-test checklist

## Known limits

- Unfamiliar merchant names are the main source of wrong categories (see the 0.66 above); corrections plus retraining are the fix.
- The SMS parser reads common alert wording, not every bank's template. An alert it can't read is listed as skipped in the preview, never imported with a guessed amount or date. Two-digit years are read as 20xx.
- Deleting your data can't take back what a shared model already learned from your corrections; the next retrain no longer sees them.
- Ask your money is only as good as the local model's SQL. Small models sometimes write a query that's blocked or fails; you get a `422` with the query shown and can rephrase. There is no automatic retry. "This month" means the month of your newest transaction.
- An LLM answer has no calibrated confidence, so those rows stay in the review queue until you confirm them. On a CPU-only machine an 8B model can add tens of seconds to an import.
- Subscriptions need 3 charges on schedule: 3 months of statements for a monthly one, 2+ years for a yearly one. Detection is relative to your newest debit, not today, and reads at most your newest 1,000 debits.
- Rate-limit counters live in the API process: fine for one instance, but they reset on restart.
- Retraining reads at most 1,000 feedback rows (Supabase's default page size).
