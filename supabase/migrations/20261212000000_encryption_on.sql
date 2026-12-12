-- Turns column encryption on: the previous migration only encrypted when someone configured a key.

-- 1. A random key in Supabase Vault (encrypted under a root key kept outside the database). Never in the repo.
do $$
begin
  if to_regclass('vault.secrets') is not null
     and not exists (select 1 from vault.decrypted_secrets where name = 'ledgerlens_field_key') then
    perform vault.create_secret(encode(extensions.gen_random_bytes(32), 'base64'), 'ledgerlens_field_key');
  end if;
end $$;

-- 2. dedupe_hash was generated from raw_narration, so redacting it would merge different payments.
--    Keep the same values, but compute them in the trigger while the plaintext is still there.
alter table public.transactions alter column dedupe_hash drop expression;

create or replace function public.trg_encrypt_transaction_pii()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if tg_op = 'INSERT' and new.raw_narration = '[ENCRYPTED]' then
    raise exception 'raw_narration "[ENCRYPTED]" is reserved' using errcode = '22023';
  end if;
  if new.raw_narration is distinct from '[ENCRYPTED]' then
    new.dedupe_hash := md5(
      (new.txn_date - date '2000-01-01')::text || '|' || new.raw_narration || '|' || new.amount::text || '|'
      || new.txn_type || '|' || coalesce(new.balance::text, '#' || new.occurrence_index::text));
    new.raw_narration_enc := public.encrypt_pii(new.raw_narration);
    -- a missing key must stop the write, never store the narration in the clear
    if new.raw_narration_enc is null and new.raw_narration is not null then
      raise exception 'encryption key missing: nothing was saved' using errcode = '55000';
    end if;
    new.raw_narration := '[ENCRYPTED]';
  end if;
  return new;
end;
$$;

-- 3. The key is 256 random bits, so PGP's slow password stretching buys nothing: it made reads ~30x slower.
create or replace function public.encrypt_pii(plaintext text)
returns bytea
language sql
stable
security definer
set search_path = ''
as $$
  select extensions.pgp_sym_encrypt(plaintext, private.field_encryption_key(), 'cipher-algo=aes256, s2k-mode=1');
$$;

-- 4. Encrypt what is already stored.
update public.transactions set raw_narration = raw_narration where raw_narration <> '[ENCRYPTED]';
