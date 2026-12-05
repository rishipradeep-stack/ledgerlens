-- Run with: npx supabase test db
-- Proves column-level AES-256 encryption works and enforces owner-only decryption under RLS.
begin;
create extension if not exists pgtap with schema extensions;
select plan(9);

select has_extension('pgcrypto', 'pgcrypto extension is enabled');
select ok(not has_schema_privilege('authenticated', 'private', 'usage'),
  'authenticated users cannot access private key schema');
select ok(not has_function_privilege('anon', 'public.decrypt_pii(uuid, bytea)', 'execute'),
  'anon cannot execute decrypt_pii');

insert into auth.users (id, email) values
  ('11111111-1111-1111-1111-111111111111', 'enc-a@test.local'),
  ('22222222-2222-2222-2222-222222222222', 'enc-b@test.local');

-- Provision an ephemeral encryption key for this transaction only.
set local app.encryption_key = 'ephemeral-test-only-32byte-master-key';
set local app.redact_plaintext = 'on';

set local role authenticated;
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';

select public.import_statement('enc.csv', 'HDFC', 'hash-enc-1', '[
  {"txn_date":"2026-05-01","raw_narration":"UPI/99887766/SWIGGY/OKICICI","clean_merchant":"Swiggy","payment_mode":"UPI","txn_type":"DEBIT","amount":420,"balance":5000}
]'::jsonb);

select ok((select raw_narration_enc is not null from public.transactions where clean_merchant = 'Swiggy'),
  'raw_narration_enc ciphertext is stored on write');
select is((select raw_narration from public.transactions where clean_merchant = 'Swiggy'), '[ENCRYPTED]',
  'plaintext raw_narration is redacted when app.redact_plaintext = on');
select is((select raw_narration from public.transactions_decrypted where clean_merchant = 'Swiggy'),
  'UPI/99887766/SWIGGY/OKICICI',
  'transactions_decrypted returns plaintext to the owning user');
select is((select position('SWIGGY' in encode(raw_narration_enc, 'escape')) from public.transactions where clean_merchant = 'Swiggy'), 0,
  'ciphertext does not contain plaintext narration');

-- Save ciphertext so user B can attempt direct decryption.
select set_config('test.enc_cipher', (select encode(raw_narration_enc, 'base64') from public.transactions where clean_merchant = 'Swiggy'), true);

set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';
select is((select count(*)::int from public.transactions_decrypted), 0,
  'user B sees zero rows in transactions_decrypted');
select is(public.decrypt_pii('11111111-1111-1111-1111-111111111111', decode(current_setting('test.enc_cipher'), 'base64')), null,
  'user B cannot decrypt user A ciphertext even when calling decrypt_pii directly');

select * from finish();
rollback;
