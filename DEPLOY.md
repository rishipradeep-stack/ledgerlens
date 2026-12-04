# Deploying LedgerLens (Phase 5)

Free tier only: **Supabase Cloud** (database + auth + storage), **Render** (FastAPI, `api/`), **Vercel** (Next.js, `web/`). The API only ever holds the public anon/publishable key; there is no `service_role` or `sb_secret_` key anywhere.

Already in the code on branch `phase-4-frontend` (Phase 5 is merged into it):
- CORS reads `ALLOWED_ORIGINS` (exact origins, comma-separated; `*` stops startup).
- `/health` answers `GET` and `HEAD`.
- Retrained models persist to a private Storage bucket: `api/app/model_store.py` and `supabase/migrations/20261207000000_models_bucket.sql`.
- [`render.yaml`](render.yaml) at the repo root.

**Placeholders:**

| Placeholder | Example | Where it comes from |
|---|---|---|
| `<ref>` | `abcdefghijklmnop` | Supabase dashboard URL `supabase.com/dashboard/project/<ref>` |
| `<api>` | `ledgerlens-api` | Render service URL `https://<api>.onrender.com` |
| `<app>` | `ledgerlens` | Vercel production domain `https://<app>.vercel.app` |
| `<scope>` | `rishis-projects` | Vercel team/account slug (end of every preview URL) |

**Branches:** `phase-5-deploy` (API + infra) is merged into `phase-4-frontend` (web), so Render and Vercel previews both build `phase-4-frontend` until the final merge into `main`.

---

## 1. Supabase Cloud

### 1.1 CLI version

```powershell
npx supabase --version
```

This guide uses **v3** syntax (v3.0.0, 2026-11-02):
- `db push` and `migration list` hit the **local** stack unless you pass `--remote`. A bare `--remote` means the linked project.
- Any change to a hosted project asks `y/N`, defaulting to **No**. Add `--yes` in CI.
- `--linked` / `--project-ref` / `--db-url` still work but are deprecated.

On **2.x**, drop `--remote` (2.x pushes to the linked project by default). `supabase/config.jsonc` already uses `local_smtp`, which v3 requires.

### 1.2 Create, link, push

Create the project in the dashboard: **New project**, Free plan, region **Southeast Asia (Singapore)**, to match `region: singapore` in `render.yaml`. Or use the CLI (it prompts for the database password; keep that in your password manager, nothing in the app uses it):

```powershell
npx supabase login
```
```powershell
npx supabase orgs list
```
```powershell
npx supabase projects create ledgerlens --org-id <org-id> --region ap-southeast-1
```

From the repo root:

```powershell
npx supabase link --project-ref <ref>
```
```powershell
npx supabase db push --remote --dry-run
```
```powershell
npx supabase db push --remote
```
```powershell
npx supabase migration list --remote
```

Answer `y` at the confirmation. All four migrations should show a remote timestamp:
- `init`
- `ml_categories_anomalies`
- `dedupe_occurrence_index`
- `models_bucket`

**Storage** should show a private `models` bucket.

### 1.3 Keys

**Project Settings → API Keys**: copy the **Project URL** and the **Publishable key** (`sb_publishable_...`). The legacy **anon** key also works; the code calls it `SUPABASE_ANON_KEY` either way. Never copy the **Secret** / `service_role` key into Render, Vercel or any `.env`.

### 1.4 Auth settings

**Authentication → URL Configuration**:
- **Site URL**: `https://<app>.vercel.app`
- **Redirect URLs**:
  - `http://localhost:3000/**`
  - `https://<app>.vercel.app/**`
  - `https://<app>-git-phase-4-frontend-<scope>.vercel.app/**`

These are exact hosts on purpose. A `*-<scope>.vercel.app` wildcard would also match a stranger's Vercel team whose slug ends in `-<scope>`.

The web app signs in with email + password, so redirects only matter for the sign-up confirmation email. That email links to the Site URL, because `signUp` passes no `emailRedirectTo`.

**Email confirmation:** hosted projects have **Confirm email** on, but Supabase's built-in mailer only delivers to your org's team members and is heavily rate-limited. Create test users by hand: **Authentication → Users → Add user → Create new user**, tick **Auto Confirm User**. You need:
- your own account (it becomes admin)
- `smoke-a@…` and `smoke-b@…` (throwaway, for §5)

Public sign-ups need custom SMTP (Authentication → Emails → SMTP Settings). The alternative is turning **Confirm email** off (Authentication → Sign In / Providers → Email), which accepts unverified addresses.

Don't run `supabase config push --remote`. It would overwrite these settings with `config.jsonc`'s local values (`site_url: http://127.0.0.1:3000`).

### 1.5 Make yourself admin (for `POST /api/ml/retrain-from-feedback`)

SQL Editor (runs as `postgres`, no service key involved):

```sql
update auth.users
set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"role": "admin"}'::jsonb
where email = 'you@example.com'
returning email, raw_app_meta_data;
```

Sign out and back in: `app_metadata.role` is only in tokens issued after the change.

---

## 2. Render (API from `api/`)

### 2.1 Blueprint

1. Push `phase-4-frontend` (it holds `render.yaml`).
2. Render dashboard → **New → Blueprint** → connect `rishipradeep-stack/ledgerlens` → branch `phase-4-frontend`.
3. Fill the `sync: false` values (table below) → **Apply**.

The first build installs scikit-learn etc. At startup the API trains the categorizer (~5 s), or downloads the stored one (§3B), before it serves.

The same settings by hand (**New → Web Service**):

| Setting | Value |
|---|---|
| Branch | `phase-4-frontend` |
| Root Directory | `api` |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Instance / Region | Free / Singapore |
| Health Check Path | `/health` |

### 2.2 Environment variables

| Key | Value |
|---|---|
| `PYTHON_VERSION` | `3.13` (set by `render.yaml`; same as CI) |
| `SUPABASE_URL` | `https://<ref>.supabase.co` |
| `SUPABASE_ANON_KEY` | `sb_publishable_...` |
| `ALLOWED_ORIGINS` | `http://localhost:3000,https://<app>.vercel.app,https://<app>-git-phase-4-frontend-<scope>.vercel.app` |
| `MODEL_SYNC_EMAIL` / `MODEL_SYNC_PASSWORD` | optional, §3B (empty = off) |

No JWT secret is needed. `app/auth.py` verifies tokens locally against the project's public keys (JWKS). On legacy HS256 projects it asks Supabase Auth instead. Changing `ALLOWED_ORIGINS` needs a redeploy (**Save and deploy**), because it's read at startup.

Locally, `api/.env` now uses `ALLOWED_ORIGINS` instead of `WEB_ORIGIN`. The default is still `http://localhost:3000`, so an old `.env` keeps working.

---

## 3. Cold starts and model persistence

### 3A. Keep-alive

Render's free instances sleep after 15 minutes idle; the first request after that waits about a minute.

**cron-job.org:** **Create cronjob**
- URL `https://<api>.onrender.com/health`
- every 14 minutes (custom schedule, minutes `*/14`)
- method GET

Or **UptimeRobot:** HTTP(s) monitor on the same URL, 5-minute interval. Its HEAD requests work now that `/health` answers them.

Render gives 750 free hours a month per workspace. One always-on service uses about 744, so keep only one service warm.

A Supabase free project still pauses after 7 days without database traffic. Pinging Render doesn't count, so use the app or open the dashboard at least weekly.

### 3B. Persist the retrained model (optional)

Render wipes the disk on every deploy and restart, so a model promoted by `retrain-from-feedback` would be lost and the API would fall back to the freshly trained baseline.

With persistence on:
- A promoted model is uploaded with **the admin's own token**.
- At startup the API downloads it by signing in as a dedicated **`model_reader`** user.
- Storage RLS lets only `admin` write and only `admin` + `model_reader` read. The model is trained on every user's corrections, so it isn't public. Writes are admin-only because the API unpickles the file.
- `supabase/tests/storage_models_test.sql` proves those rules.

1. The migration already created the bucket (§1.2).
2. Generate a password:
   ```powershell
   $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b)
   ```
3. **Authentication → Users → Add user → Create new user**: `model-sync@<a-domain-you-control>`, that password, **Auto Confirm User**.
4. SQL Editor:
   ```sql
   update auth.users
   set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"role": "model_reader"}'::jsonb
   where email = 'model-sync@<a-domain-you-control>'
   returning email, raw_app_meta_data;
   ```
5. Render: set `MODEL_SYNC_EMAIL` and `MODEL_SYNC_PASSWORD` → **Save and deploy**. Wrong credentials stop startup on purpose, and Render keeps the previous deploy live.

Each retrain stores `categorizer.joblib.sha256` (an HMAC keyed with `MODEL_SYNC_PASSWORD`) next to the model; a model whose signature doesn't match is ignored and the API serves the one trained from code. So after changing that password, run a retrain to re-sign the stored model.

---

## 4. Vercel (web from `web/`)

### 4.1 Project

vercel.com → **Add New → Project** → import `ledgerlens`:
- **Root Directory**: `web`
- **Framework**: Next.js (auto-detected)
- Build / Install / Output: defaults

Environment variables, for **Production, Preview and Development**:

| Key | Value |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | `https://<ref>.supabase.co` |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | `sb_publishable_...` |
| `NEXT_PUBLIC_API_URL` | `https://<api>.onrender.com` (no trailing slash) |

→ **Deploy**. `NEXT_PUBLIC_*` values are baked in at build time, so **Redeploy** after changing one.

CLI equivalent, from the repo root. Each `env add` prompts for the value; for `preview`, leave the branch empty to cover all branches.

```powershell
npx vercel link
```
```powershell
npx vercel env add NEXT_PUBLIC_API_URL production
```
```powershell
npx vercel env add NEXT_PUBLIC_API_URL preview
```

Repeat for the two Supabase variables.

### 4.2 Preview deployments for `phase-4-frontend`

Nothing to switch on. Vercel builds **Production** from `main` (**Settings → Environments → Production → Branch Tracking**) and a **Preview** for every push to any other branch. Until the merge, Production is still the Phase 1 scaffold; test on the preview.

1. Push the branch:
   ```powershell
   git push origin phase-4-frontend
   ```
2. The stable branch URL is `https://<app>-git-phase-4-frontend-<scope>.vercel.app`. Copy it from the deployment's **Domains** list (Vercel shortens long ones). Every push also gets a per-commit URL.
3. **Test on the branch URL.** It's the one in `ALLOWED_ORIGINS` and the Supabase Redirect URLs. Per-commit URLs fail CORS by design.
4. Previews sit behind **Vercel Authentication** by default (log in to Vercel to open them). Calls to Render aren't affected.

---

## 5. Cloud smoke test (PowerShell)

```powershell
$API = "https://<api>.onrender.com"; $SB = "https://<ref>.supabase.co"; $KEY = "sb_publishable_..."; $WEB = "https://<app>-git-phase-4-frontend-<scope>.vercel.app"
```

**1. Health.** Allow about a minute if it was asleep.
```powershell
Invoke-RestMethod "$API/health"
```

**2. CORS.** Your origin gets `200` plus `access-control-allow-origin: $WEB`; a stranger gets `400` and no header.
```powershell
curl.exe -si -X OPTIONS "$API/health" -H "Origin: $WEB" -H "Access-Control-Request-Method: GET" | Select-String "^HTTP|access-control-allow-origin"
```
```powershell
curl.exe -si -X OPTIONS "$API/health" -H "Origin: https://evil.example" -H "Access-Control-Request-Method: GET" | Select-String "^HTTP|access-control-allow-origin"
```

**3. Login.** Open `$WEB`, sign in as smoke user A, and click **Load demo statement** on the empty dashboard. Then get tokens for the API checks. A credential dialog opens each time, so passwords stay out of shell history.
```powershell
function Get-SbSession($msg) { $c = Get-Credential -Message $msg; Invoke-RestMethod -Method Post "$SB/auth/v1/token?grant_type=password" -Headers @{ apikey = $KEY } -ContentType "application/json" -Body (@{ email = $c.UserName; password = $c.GetNetworkCredential().Password } | ConvertTo-Json) }
```
```powershell
$A = Get-SbSession "Smoke user A"; $B = Get-SbSession "Smoke user B"; $HA = @{ Authorization = "Bearer $($A.access_token)" }; $HB = @{ Authorization = "Bearer $($B.access_token)" }
```

**4. No token, no data.** Expect `401`.
```powershell
curl.exe -s -o NUL -w "%{http_code}`n" "$API/api/transactions"
```

**5. Seed.** If you already clicked the button in step 3, this returns `409 Demo data is already loaded in your account`, which also passes.
```powershell
Invoke-RestMethod -Method Post "$API/api/demo/seed" -Headers $HA
```

**6. Read as A.** Expect `total` > 0 and categorized rows.
```powershell
$p = Invoke-RestMethod "$API/api/transactions" -Headers $HA; $p.total; $p.items | Select-Object -First 5 txn_date, clean_merchant, amount, category
```

**7. RLS isolation.** All three must print `0`.
```powershell
(Invoke-RestMethod "$API/api/transactions" -Headers $HB).total
```
```powershell
@(Invoke-RestMethod "$SB/rest/v1/transactions?select=id&user_id=eq.$($A.user.id)" -Headers ($HB + @{ apikey = $KEY })).Count
```
```powershell
@(Invoke-RestMethod "$SB/rest/v1/transactions?select=id" -Headers @{ apikey = $KEY }).Count
```
The first is B through the API. The second is B asking PostgREST directly for A's rows. The third is anonymous; a `401` error also passes.

**8. Admin gate.** Expect `403`.
```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -X POST "$API/api/ml/retrain-from-feedback" -H "Authorization: Bearer $($B.access_token)"
```

**9. Retrain as yourself and check persistence (§3B).** Do this after the admin SQL and a fresh login.
```powershell
$Me = Get-SbSession "Admin (you)"; Invoke-RestMethod -Method Post "$API/api/ml/retrain-from-feedback?force=true" -Headers @{ Authorization = "Bearer $($Me.access_token)" }
```
- `promoted: True`.
- **Storage → models** holds `categorizer.joblib`.
- Render **Manual Deploy → Deploy latest commit** → **Logs** shows `model store: loaded the retrained model from Supabase Storage`.

**10. Keep-alive.** After 30 idle minutes, cron-job.org's history shows `200`s and step 1 answers instantly.

---

## 6. Merging the MVP into `main`

1. Merge `phase-4-frontend` (which already contains `phase-5-deploy`) into `main` (PR; CI must pass).
2. Render: set the branch to `main`, both in `render.yaml` (`branch: main`) and in the service's **Settings → Build & Deploy → Branch**.
3. Optional: drop `http://localhost:3000` and the preview URL from `ALLOWED_ORIGINS` and the Supabase Redirect URLs.
4. Check that no secret key reached the code:
   ```powershell
   git grep -nE "sb_secret_|service_role" -- api web
   ```
   Expect no output. (`SUPABASE_SERVICE_ROLE_KEY` in `.github/workflows/ci.yml` is CI-only: the integration tests use the local stack's key to create test users. It never reaches Render.)
5. Run §5 steps 1, 2, 6 and 7 against production (`$WEB = "https://<app>.vercel.app"`).

Sources: [Supabase CLI v3 changelog](https://supabase.com/changelog/supabase-cli-v3), [Render: Python version](https://render.com/docs/python-version), [Supabase Storage access control](https://supabase.com/docs/guides/storage/security/access-control).
