-- Enterprise Section 1: Column-level AES-256 encryption via pgcrypto + Vault/GUC key management.
-- Note: numbered 20261211000000 so it applies cleanly after 20261210000000_delete_my_data.sql.

create extension if not exists pgcrypto with schema extensions;

-- Private schema holds key lookup so neither PostgREST nor authenticated users can inspect key material.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create or replace function private.field_encryption_key()
returns text
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_key text;
begin
  -- Prefer Supabase Vault when enabled (cloud / local Vault), fall back to session/DB setting.
  if to_regclass('vault.decrypted_secrets') is not null then
    execute 'select decrypted_secret from vault.decrypted_secrets where name = ''ledgerlens_field_key'' limit 1'
      into v_key;
  end if;
  if coalesce(v_key, '') = '' then
    v_key := nullif(current_setting('app.encryption_key', true), '');
  end if;
  return v_key;
end;
$$;

revoke all on function private.field_encryption_key() from public, anon, authenticated;

-- Encrypted columns on statements and transactions.
alter table public.statements
  add column if not exists account_ref text,
  add column if not exists account_ref_enc bytea;

alter table public.transactions
  add column if not exists raw_narration_enc bytea;

-- Indexes on searchable/filterable aggregate fields for dashboard charts & Text-to-SQL speed.
create index if not exists transactions_user_category_idx
  on public.transactions (user_id, effective_category);
create index if not exists transactions_user_merchant_idx
  on public.transactions (user_id, clean_merchant);
create index if not exists transactions_user_anomaly_idx
  on public.transactions (user_id, txn_date desc)
  where is_anomaly = true;

-- Encrypt plaintext using AES-256 (returns NULL when no key is configured so local dev without a key works).
create or replace function public.encrypt_pii(plaintext text)
returns bytea
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_key text;
begin
  if plaintext is null then
    return null;
  end if;
  v_key := private.field_encryption_key();
  if v_key is null then
    return null;
  end if;
  return extensions.pgp_sym_encrypt(plaintext, v_key, 'cipher-algo=aes256');
end;
$$;

revoke all on function public.encrypt_pii(text) from public, anon;
grant execute on function public.encrypt_pii(text) to authenticated;

-- Decrypt ciphertext only when the caller owns the row (or is a verified admin).
create or replace function public.decrypt_pii(row_user_id uuid, ciphertext bytea)
returns text
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_key text;
  v_uid uuid := auth.uid();
  v_is_admin boolean := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'admin';
begin
  if ciphertext is null then
    return null;
  end if;
  if v_uid is null or (row_user_id is distinct from v_uid and not v_is_admin) then
    return null;
  end if;
  v_key := private.field_encryption_key();
  if v_key is null then
    return null;
  end if;
  return extensions.pgp_sym_decrypt(ciphertext, v_key);
end;
$$;

revoke all on function public.decrypt_pii(uuid, bytea) from public, anon;
grant execute on function public.decrypt_pii(uuid, bytea) to authenticated;

create or replace function public.trg_encrypt_transaction_pii()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.raw_narration is not null and new.raw_narration <> '[ENCRYPTED]' then
    new.raw_narration_enc := coalesce(public.encrypt_pii(new.raw_narration), new.raw_narration_enc);
    if current_setting('app.redact_plaintext', true) = 'on' and new.raw_narration_enc is not null then
      new.raw_narration := '[ENCRYPTED]';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists encrypt_transaction_pii on public.transactions;
create trigger encrypt_transaction_pii
  before insert or update of raw_narration on public.transactions
  for each row execute function public.trg_encrypt_transaction_pii();

create or replace function public.trg_encrypt_statement_pii()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.account_ref is not null and new.account_ref <> '[ENCRYPTED]' then
    new.account_ref_enc := coalesce(public.encrypt_pii(new.account_ref), new.account_ref_enc);
    if current_setting('app.redact_plaintext', true) = 'on' and new.account_ref_enc is not null then
      new.account_ref := '[ENCRYPTED]';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists encrypt_statement_pii on public.statements;
create trigger encrypt_statement_pii
  before insert or update of account_ref on public.statements
  for each row execute function public.trg_encrypt_statement_pii();

-- Authenticated user-scoped views (security_invoker enforces caller RLS on base tables).
create or replace view public.transactions_decrypted
with (security_invoker = true) as
select
  t.id,
  t.statement_id,
  t.user_id,
  t.txn_date,
  case
    when t.raw_narration_enc is not null then coalesce(public.decrypt_pii(t.user_id, t.raw_narration_enc), t.raw_narration)
    else t.raw_narration
  end as raw_narration,
  t.clean_merchant,
  t.payment_mode,
  t.txn_type,
  t.amount,
  t.balance,
  t.occurrence_index,
  t.category,
  t.confidence_score,
  t.prediction_source,
  t.user_corrected_category,
  t.effective_category,
  t.is_anomaly,
  t.anomaly_reason,
  t.created_at
from public.transactions t;

create or replace view public.statements_decrypted
with (security_invoker = true) as
select
  s.id,
  s.user_id,
  s.filename,
  s.bank_name,
  case
    when s.account_ref_enc is not null then coalesce(public.decrypt_pii(s.user_id, s.account_ref_enc), s.account_ref)
    else s.account_ref
  end as account_ref,
  s.file_hash,
  s.uploaded_at,
  s.total_credits,
  s.total_debits
from public.statements s;

revoke all on public.transactions_decrypted from public, anon;
grant select on public.transactions_decrypted to authenticated;
revoke all on public.statements_decrypted from public, anon;
grant select on public.statements_decrypted to authenticated;

-- Admin retraining feed decrypts raw_narration_enc when plaintext was redacted.
create or replace function public.category_feedback()
returns table (raw_narration text, txn_type text, category text)
language sql
stable
security definer
set search_path = ''
as $$
  select
    case
      when t.raw_narration = '[ENCRYPTED]' and t.raw_narration_enc is not null
        then coalesce(public.decrypt_pii(t.user_id, t.raw_narration_enc), t.raw_narration)
      else t.raw_narration
    end as raw_narration,
    t.txn_type,
    t.user_corrected_category
  from public.transactions t
  where t.user_corrected_category is not null
    and coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'admin';
$$;

revoke execute on function public.category_feedback from public, anon;
grant execute on function public.category_feedback to authenticated;
