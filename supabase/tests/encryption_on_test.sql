begin;
create extension if not exists pgtap with schema extensions;
select plan(4);
insert into auth.users (id, email) values ('33333333-3333-3333-3333-333333333333', 'enc-on@test.local');
set local role authenticated;
set local request.jwt.claim.sub = '33333333-3333-3333-3333-333333333333';
-- two different payments, same day, amount and balance: redaction must not merge them
select public.import_statement('e.csv', 'HDFC', 'hash-on-1', '[
  {"txn_date":"2026-05-01","raw_narration":"UPI/1/SWIGGY","clean_merchant":"Swiggy","payment_mode":"UPI","txn_type":"DEBIT","amount":100,"balance":500},
  {"txn_date":"2026-05-01","raw_narration":"UPI/2/ZOMATO","clean_merchant":"Zomato","payment_mode":"UPI","txn_type":"DEBIT","amount":100,"balance":500}
]'::jsonb);
select is((select count(*)::int from public.transactions), 2, 'different narrations are not treated as duplicates');
select is((select count(*)::int from public.transactions where raw_narration = '[ENCRYPTED]'), 2,
  'encrypted by default, with no settings');
select is((select string_agg(raw_narration, ',' order by raw_narration) from public.transactions_decrypted),
  'UPI/1/SWIGGY,UPI/2/ZOMATO', 'the owner reads plaintext through the view');
reset role;
delete from vault.secrets where name = 'ledgerlens_field_key'; -- rolled back below
set local role authenticated;
select throws_ok($$select public.import_statement('f.csv', 'HDFC', 'hash-on-2', '[
  {"txn_date":"2026-05-02","raw_narration":"UPI/3/AMAZON","clean_merchant":"Amazon","payment_mode":"UPI","txn_type":"DEBIT","amount":50,"balance":450}
]'::jsonb)$$, '55000', null, 'no key, no write');
select * from finish();
rollback;
