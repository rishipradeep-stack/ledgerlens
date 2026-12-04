-- Run with: npx supabase test db
-- delete_my_data(): removes everything the caller owns and nothing anyone else owns.
begin;
create extension if not exists pgtap with schema extensions;
select plan(9);

insert into auth.users (id, email) values
  ('11111111-1111-1111-1111-111111111111', 'a@test.local'),
  ('22222222-2222-2222-2222-222222222222', 'b@test.local');

set local role authenticated;
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';
select public.import_statement('a1.csv', 'HDFC', 'hash-a1', '[
  {"txn_date":"2026-01-05","raw_narration":"UPI/1/SWIGGY/OKICICI","clean_merchant":"Swiggy","payment_mode":"UPI","txn_type":"DEBIT","amount":250,"balance":null},
  {"txn_date":"2026-01-06","raw_narration":"UPI/2/ZOMATO/OKICICI","clean_merchant":"Zomato","payment_mode":"UPI","txn_type":"DEBIT","amount":350,"balance":null}
]'::jsonb);
select public.import_statement('a2.csv', 'HDFC', 'hash-a2', '[
  {"txn_date":"2026-02-05","raw_narration":"ACH/NETFLIX","clean_merchant":"Netflix","payment_mode":"ACH","txn_type":"DEBIT","amount":649,"balance":null}
]'::jsonb);
update public.transactions set user_corrected_category = 'Shopping' where clean_merchant = 'Zomato';

set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';
select public.import_statement('b.csv', 'SBI', 'hash-b', '[
  {"txn_date":"2026-01-07","raw_narration":"POS CROMA","clean_merchant":"Croma","payment_mode":"CARD","txn_type":"DEBIT","amount":9999,"balance":null}
]'::jsonb);

-- B tries to reach A's rows
delete from public.statements where user_id = '11111111-1111-1111-1111-111111111111';
select throws_ok($$delete from public.transactions$$, '42501', null, 'transactions cannot be deleted one by one (no DELETE grant)');

-- A deletes their data
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';
select is((select count(*)::int from public.statements), 2, 'B''s delete aimed at A''s statements removed nothing');
select is(public.delete_my_data(), '{"statements_deleted":2,"transactions_deleted":3}'::jsonb,
  'A''s call reports what it removed, corrections included');
select is((select count(*)::int from public.statements), 0, 'A has no statements left');
select is((select count(*)::int from public.transactions), 0, 'A has no transactions (or corrections) left');
select is(public.delete_my_data(), '{"statements_deleted":0,"transactions_deleted":0}'::jsonb, 'calling it again is harmless');

set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';
select is((select count(*)::int from public.transactions), 1, 'B''s data is untouched');

reset role;
select ok(not has_function_privilege('anon', 'public.delete_my_data()', 'execute'), 'signed-out callers (anon) cannot run it');
select is((select count(*)::int from public.transactions where user_id = '22222222-2222-2222-2222-222222222222'), 1,
  'B''s row is really still there (checked without RLS)');

select * from finish();
rollback;
