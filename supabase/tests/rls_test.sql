-- Run with: npx supabase test db
-- Proves user B can never read, change or forge user A's data, and that imports are atomic and deduplicated.
begin;
create extension if not exists pgtap with schema extensions;
select plan(22);

insert into auth.users (id, email) values
  ('11111111-1111-1111-1111-111111111111', 'a@test.local'),
  ('22222222-2222-2222-2222-222222222222', 'b@test.local');

-- act as user A
set local role authenticated;
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';

select is(
  (select public.import_statement('jan.csv', 'HDFC', 'hash-jan', '[
     {"txn_date":"2026-01-05","raw_narration":"UPI/418293841/SWIGGY/OKICICI","clean_merchant":"Swiggy","payment_mode":"UPI","txn_type":"DEBIT","amount":250,"balance":9750},
     {"txn_date":"2026-01-06","raw_narration":"NEFT-ACME-SALARY","clean_merchant":"Acme","payment_mode":"NEFT","txn_type":"CREDIT","amount":85000,"balance":94750}
   ]'::jsonb) - 'statement_id' - 'uploaded_at'),
  '{"filename":"jan.csv","bank_name":"HDFC","total_credits":85000,"total_debits":250,"parsed":2,"inserted":2,"duplicates_skipped":0,"anomalies":0}'::jsonb,
  'import saves the statement, its totals and its transactions');

select is(
  (select public.import_statement('jan-feb.csv', 'HDFC', 'hash-janfeb', '[
     {"txn_date":"2026-01-06","raw_narration":"NEFT-ACME-SALARY","clean_merchant":"Acme","payment_mode":"NEFT","txn_type":"CREDIT","amount":85000,"balance":94750},
     {"txn_date":"2026-02-01","raw_narration":"ACH/NETFLIX","clean_merchant":"Netflix","payment_mode":"ACH","txn_type":"DEBIT","amount":649,"balance":94101},
     {"txn_date":"2026-02-01","raw_narration":"ACH/NETFLIX","clean_merchant":"Netflix","payment_mode":"ACH","txn_type":"DEBIT","amount":649,"balance":93452}
   ]'::jsonb) ->> 'inserted')::int,
  2,
  'overlapping statement: the repeated salary is skipped, the double Netflix charge is kept');

select throws_ok(
  $$select public.import_statement('jan-again.csv', 'HDFC', 'hash-jan', '[]'::jsonb)$$,
  '23505', null, 'the same file cannot be imported twice');

select throws_ok(
  $$select public.import_statement('bad.csv', null, 'hash-bad', '[
     {"txn_date":"2026-03-01","raw_narration":"ok","clean_merchant":"Ok","payment_mode":"UPI","txn_type":"DEBIT","amount":10,"balance":null},
     {"txn_date":"2026-03-02","raw_narration":"bad","clean_merchant":"Bad","payment_mode":"UPI","txn_type":"DEBIT","amount":-5,"balance":null}
   ]'::jsonb)$$,
  '23514', null, 'a negative amount is rejected');
select is((select count(*)::int from public.statements where file_hash = 'hash-bad'), 0,
  'a failed import leaves no half-saved statement');

select is((select count(*)::int from public.transactions), 4, 'A sees their own 4 transactions');

update public.transactions set user_corrected_category = 'Food & Dining' where clean_merchant = 'Swiggy';
select is((select effective_category from public.transactions where clean_merchant = 'Swiggy'), 'Food & Dining',
  'a user correction becomes the effective category');

select throws_ok(
  $$update public.transactions set user_corrected_category = 'Not A Category' where clean_merchant = 'Swiggy'$$,
  '23503', null, 'unknown categories are rejected');

select throws_ok(
  $$update public.transactions set amount = 1$$,
  '42501', null, 'users cannot rewrite amounts, only categories');

select is(
  (select public.import_statement('mar.csv', null, 'hash-mar', '[
     {"txn_date":"2026-03-01","raw_narration":"POS LUXE DUBAI","clean_merchant":"Luxe","payment_mode":"CARD","txn_type":"DEBIT","amount":48999,"balance":1,
      "category":"Shopping","confidence_score":0.91,"prediction_source":"ml","is_anomaly":true,"anomaly_reason":"39x your typical Shopping spend"}
   ]'::jsonb) ->> 'anomalies')::int,
  1, 'import stores model category, confidence and anomaly flag');

select is((select prediction_source from public.transactions where clean_merchant = 'Luxe'), 'ml',
  'import stores which tier of the categorizer chose the category');

select throws_ok($$update public.transactions set prediction_source = 'rule'$$, '42501', null,
  'users cannot rewrite which tier chose a category');

select is((select count(*)::int from public.category_feedback()), 0,
  'a normal user cannot read the correction feed used for retraining');

set local request.jwt.claims = '{"sub":"11111111-1111-1111-1111-111111111111","app_metadata":{"role":"admin"}}';
-- Filtered to this test's row: the feed covers every user, so a dev database with real corrections still passes.
select is((select array_agg(row(txn_type, category)::text) from public.category_feedback()
           where raw_narration = 'UPI/418293841/SWIGGY/OKICICI'), array['(DEBIT,"Food & Dining")'],
  'an admin gets corrections (narration, direction, category only)');
reset request.jwt.claims;

select set_config('test.a_statement', (select id::text from public.statements where file_hash = 'hash-jan'), true);

-- act as user B
set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';

select is((select count(*)::int from public.transactions), 0, 'B cannot see A''s transactions');
select is((select count(*)::int from public.statements), 0, 'B cannot see A''s statements');

select throws_ok(
  $$insert into public.statements (user_id, filename, file_hash)
    values ('11111111-1111-1111-1111-111111111111', 'forged.csv', 'x')$$,
  '42501', null, 'B cannot create a statement as A');

select throws_ok(
  $$insert into public.transactions (statement_id, txn_date, raw_narration, clean_merchant, payment_mode, txn_type, amount)
    values (current_setting('test.a_statement')::uuid, '2026-10-02', 'sneaky', 'X', 'UPI', 'DEBIT', 1)$$,
  '23503', null, 'B cannot attach a transaction to A''s statement, even knowing its id');

update public.transactions set user_corrected_category = 'Shopping';
delete from public.statements;  -- the only DELETE users have; it cascades to transactions

-- back to A: their rows must be untouched
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';
select is((select effective_category from public.transactions where clean_merchant = 'Swiggy'), 'Food & Dining',
  'B''s update did not change A''s row');
select is((select count(*)::int from public.transactions), 5, 'B''s delete did not remove A''s rows');

-- statements without a balance column
select is(
  (select public.import_statement('nobal-1.csv', null, 'hash-nobal-1', '[
     {"txn_date":"2026-04-01","raw_narration":"UPI/1/CHAI POINT","clean_merchant":"Chai Point","payment_mode":"UPI","txn_type":"DEBIT","amount":40,"balance":null,"occurrence_index":1},
     {"txn_date":"2026-04-01","raw_narration":"UPI/1/CHAI POINT","clean_merchant":"Chai Point","payment_mode":"UPI","txn_type":"DEBIT","amount":40,"balance":null,"occurrence_index":2}
   ]'::jsonb) ->> 'inserted')::int,
  2, 'no balance column: two identical same-day charges are both kept');
select is(
  (select public.import_statement('nobal-2.csv', null, 'hash-nobal-2', '[
     {"txn_date":"2026-04-01","raw_narration":"UPI/1/CHAI POINT","clean_merchant":"Chai Point","payment_mode":"UPI","txn_type":"DEBIT","amount":40,"balance":null,"occurrence_index":1},
     {"txn_date":"2026-04-01","raw_narration":"UPI/1/CHAI POINT","clean_merchant":"Chai Point","payment_mode":"UPI","txn_type":"DEBIT","amount":40,"balance":null,"occurrence_index":2},
     {"txn_date":"2026-04-02","raw_narration":"UPI/1/CHAI POINT","clean_merchant":"Chai Point","payment_mode":"UPI","txn_type":"DEBIT","amount":40,"balance":null,"occurrence_index":1}
   ]'::jsonb) - 'statement_id' - 'uploaded_at' - 'filename' - 'bank_name' - 'total_credits' - 'total_debits'),
  '{"parsed":3,"inserted":1,"duplicates_skipped":2,"anomalies":0}'::jsonb,
  'no balance column: an overlapping statement still skips rows already saved');

select * from finish();
rollback;
