# LedgerLens Disaster Recovery Runbook

## Recovery Objectives
- **RPO (Recovery Point Objective):**
  - Production (Supabase Pro + Point-in-Time Recovery / PITR): **<= 5 minutes** (continuous WAL archiving).
  - Standard / Local self-hosted scheduled dumps: **24 hours** (daily `pg_dump` via `scripts/backup_db.ps1` / `scripts/backup_db.sh` with 7-day rotation).
- **RTO (Recovery Time Objective):** **< 30 minutes** to restore database + redeploy stateless API (`render.yaml`) and Web (`Vercel`).

## 1. Production Supabase Automated Backups & PITR
1. Enable **Daily Backups** (7+ days) or **Point-in-Time Recovery (PITR)** in **Supabase Dashboard -> Database -> Backups**.
2. **Save the column-encryption key somewhere else** (a password manager). The migration creates it in Supabase Vault, and Vault's own root key is not part of a database dump, so **a dump restored into a new project cannot decrypt the narrations without this copy.** In the SQL editor:
   ```sql
   select decrypted_secret from vault.decrypted_secrets where name = 'ledgerlens_field_key';
   ```
   A restore brings back the encrypted rows but not this secret (checked: restored rows match, Vault is empty). Set it before anyone uses the app:
   ```sql
   select vault.create_secret('<saved key>', 'ledgerlens_field_key');
   -- if `db push` already created one in the new project:
   select vault.update_secret((select id from vault.secrets where name = 'ledgerlens_field_key'), '<saved key>');
   ```

## 2. Creating a Local / Self-Hosted Backup
- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\backup_db.ps1
  ```
- **macOS / Linux:**
  ```bash
  chmod +x scripts/backup_db.sh
  ./scripts/backup_db.sh
  ```
Backups are written to `backups/ledgerlens_YYYYMMDD_HHMMSS.dump` (custom compressed format) and dumps older than 7 days are pruned automatically.

## 3. Step-by-Step Restore & Verification (`pg_restore`)
Always test restores against a **staging or scratch database** before touching production:

1. **Create a clean target database:**
   ```bash
   createdb -h 127.0.0.1 -p 44322 -U postgres ledgerlens_restore_verify
   ```
2. **Restore schema, extensions, RLS policies, and data:**
   ```bash
   pg_restore --no-owner --no-privileges --clean --if-exists \
     -h 127.0.0.1 -p 44322 -U postgres \
     -d ledgerlens_restore_verify backups/ledgerlens_<timestamp>.dump
   ```
3. **Verify row counts, RLS, and column decryption:**
   ```bash
   psql -h 127.0.0.1 -p 44322 -U postgres -d ledgerlens_restore_verify \
     -c "SELECT count(*) FROM public.statements; SELECT count(*) FROM public.transactions;"
   ```
4. **Run the pgTAP RLS & encryption suite against the target environment:**
   ```bash
   npx supabase test db
   ```
5. **Re-point traffic / re-provision ML artifact:**
   - Ensure `MODEL_SYNC_EMAIL` / `MODEL_SYNC_PASSWORD` are set so `api/` downloads the signed `categorizer.joblib` from Supabase Storage on startup (or auto-trains the baseline in ~5 s if absent).
   - Verify `/health` returns `200 {"status": "ok"}` and `X-Request-ID` is present in response headers.
