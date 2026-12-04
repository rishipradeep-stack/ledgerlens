-- Run with: npx supabase test db
-- execute_readonly_user_query: callable by any signed-in user straight through PostgREST, so it must hold
-- on its own: read-only, own rows only, transactions/statements only, no way to change who you are.
begin;
create extension if not exists pgtap with schema extensions;
select plan(19);

insert into auth.users (id, email) values
  ('11111111-1111-1111-1111-111111111111', 'a@test.local'),
  ('22222222-2222-2222-2222-222222222222', 'b@test.local');

set local role authenticated;
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';
select public.import_statement('a.csv', 'HDFC', 'hash-a', '[
  {"txn_date":"2026-01-05","raw_narration":"UPI/1/SWIGGY/OKICICI","clean_merchant":"Swiggy","payment_mode":"UPI","txn_type":"DEBIT","amount":250,"balance":null,"category":"Food & Dining"},
  {"txn_date":"2026-01-06","raw_narration":"UPI/2/ZOMATO/OKICICI","clean_merchant":"Zomato","payment_mode":"UPI","txn_type":"DEBIT","amount":350,"balance":null,"category":"Food & Dining"},
  {"txn_date":"2026-01-07","raw_narration":"ACH/NETFLIX","clean_merchant":"Netflix","payment_mode":"ACH","txn_type":"DEBIT","amount":649,"balance":null,"category":"Subscriptions"},
  {"txn_date":"2026-01-08","raw_narration":"POS CROMA","clean_merchant":"Croma","payment_mode":"CARD","txn_type":"DEBIT","amount":9999,"balance":null,"category":"Shopping"},
  {"txn_date":"2026-01-09","raw_narration":"NEFT SALARY","clean_merchant":"Acme","payment_mode":"NEFT","txn_type":"CREDIT","amount":85000,"balance":null,"category":"Salary & Income"}
]'::jsonb);

-- what an LLM should write
select is(
  public.execute_readonly_user_query(
    'select effective_category as category, sum(amount) as total from transactions where txn_type = ''DEBIT'' group by 1 order by 2 desc')::jsonb,
  '[{"category":"Shopping","total":9999},{"category":"Subscriptions","total":649},{"category":"Food & Dining","total":600}]'::jsonb,
  'a normal aggregate runs and keeps its ORDER BY');
select is(public.execute_readonly_user_query('select count(*) as n from statements')::jsonb, '[{"n":1}]'::jsonb,
  'statements can be queried too');
select is(json_array_length(public.execute_readonly_user_query('select a.amount from transactions a, transactions b, transactions c')), 100,
  'at most 100 rows come back (125 here), whatever the query asks for');

-- writes, other tables and tricks
select throws_ok($$select public.execute_readonly_user_query('drop table transactions')$$, '42501', null, 'DROP TABLE is blocked');
select throws_ok($$select public.execute_readonly_user_query('update transactions set amount = 1')$$, '42501', null, 'UPDATE is blocked');
select throws_ok($$select public.execute_readonly_user_query('delete from transactions')$$, '42501', null, 'DELETE is blocked');
select throws_ok($$select public.execute_readonly_user_query('select 1; drop table transactions')$$, '42501', null, 'a second statement after ";" is blocked');
select throws_ok($$select public.execute_readonly_user_query('select * from pg_catalog.pg_tables')$$, '42501', null, 'pg_catalog is blocked');
select throws_ok($$select public.execute_readonly_user_query('select * from transactions -- where user_id = me')$$, '42501', null, 'comments are blocked');
select throws_ok($$select public.execute_readonly_user_query('with gone as (delete from transactions returning *) select * from gone')$$, '42501', null, 'a CTE that deletes is blocked');
select throws_ok($$select public.execute_readonly_user_query('select * from transactions for update')$$, '42501', null, 'row locks are blocked');
select throws_ok(
  $$select public.execute_readonly_user_query('select set_config(''request.jwt.claims'', ''{"sub":"22222222-2222-2222-2222-222222222222"}'', true)')$$,
  '42501', null, 'set_config (impersonating another user) is blocked');
select throws_ok($$select public.execute_readonly_user_query('select query_to_xml(''select 1'', true, true, '''')')$$, '42501', null,
  'functions off the allowlist are blocked');
select throws_ok($$select public.execute_readonly_user_query('select t.amount, c.name from transactions t, categories c')$$, '42501', null,
  'a comma join to any other table is blocked (checked on the query plan)');
select throws_ok($$select public.execute_readonly_user_query('select id, email from auth.users')$$, '42501', null, 'auth.users is out of reach');

-- user B, same queries
set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';
select is(public.execute_readonly_user_query('select count(*) as n, coalesce(sum(amount), 0) as total from transactions')::jsonb,
  '[{"n":0,"total":0}]'::jsonb, 'B sees none of A''s transactions through the function');
select is(public.execute_readonly_user_query('select * from transactions where user_id = ''11111111-1111-1111-1111-111111111111''')::jsonb,
  '[]'::jsonb, 'naming A''s user id directly still returns nothing (RLS)');

reset role;
select ok(not has_function_privilege('anon', 'public.execute_readonly_user_query(text)', 'execute'),
  'signed-out callers (anon) cannot run it');
select ok((select proconfig @> array['statement_timeout=3000ms'] from pg_proc where proname = 'execute_readonly_user_query'),
  'the 3 s statement timeout is set on the function, where PostgREST applies it before the call');

select * from finish();
rollback;
