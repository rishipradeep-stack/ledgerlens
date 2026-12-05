# LedgerLens Load & Stress Testing (Locust)

## Prerequisites

```powershell
# Install Locust in an isolated tool venv or dev environment
pip install locust
```

## Run headless stress test (500 concurrent users, 50 users/sec ramp, 1 minute)

Using a pre-minted local token:

```powershell
cd api
$env:LOCUST_TEST_TOKEN = (.venv\Scripts\python scripts\dev_token.py)
cd ..
locust -f loadtest/locustfile.py --headless -u 500 -r 50 -t 1m --host http://localhost:8000
```

Or let each simulated user sign up against local Supabase (exercises multi-tenant JWTs + RLS):

```powershell
$env:SUPABASE_URL = "http://127.0.0.1:44321"
$env:SUPABASE_ANON_KEY = "<ANON_KEY from npx supabase status>"
locust -f loadtest/locustfile.py --headless -u 500 -r 50 -t 1m --host http://localhost:8000
```

## Interpreting Metrics

- **p95 / p99 latency:** Target `< 150 ms` for `/health` and cached `GET /api/subscriptions`, `< 300 ms` for `GET /api/transactions`, and `< 500 ms` for `POST /api/ml/predict`. Rising p95 with flat RPS indicates CPU saturation (increase Gunicorn `--workers`) or thread-pool queuing.
- **Error rate (5xx):** Must remain `0%`. HTTP `429` responses reflect intentional per-user/IP rate-limiting (`10/min` on statement parsing, `30/min` on ML prediction).
- **Bottleneck signals:**
  - `502` / connection resets under high `-u`: single-worker Uvicorn saturation → run Gunicorn with `-k uvicorn.workers.UvicornWorker -w 4`.
  - Postgres `too many connections` / slow queries: ensure `DATABASE_URL` uses Supavisor transaction pooling (port `6543`) and indexes from `20261211000000_column_encryption.sql` are applied.
