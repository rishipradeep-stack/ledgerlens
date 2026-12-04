-- Run with: npx supabase test db
-- Proves user B can never read, change or forge user A's data.
begin;
create extension if not exists pgtap with schema extensions;
select plan(8);

insert into auth.users (id, email) values
  ('11111111-1111-1111-1111-111111111111', 'a@test.local'),
  ('22222222-2222-2222-2222-222222222222', 'b@test.local');

-- act as user A
set local role authenticated;
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';

insert into public.accounts (id, name, last4)
  values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'A savings', '1234');
insert into public.transactions (account_id, date, raw_narration, clean_merchant, payment_mode, type, amount, dedupe_hash)
  values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', '2026-10-01', 'UPI/418293841/SWIGGY/OKICICI', 'Swiggy', 'UPI', 'DEBIT', 250.00, 'h1');

select is((select count(*)::int from public.transactions), 1, 'A sees their own transaction');

select throws_ok(
  $$insert into public.transactions (date, raw_narration, clean_merchant, payment_mode, type, amount, dedupe_hash)
    values ('2026-10-02', 'x', 'X', 'UPI', 'DEBIT', -5, 'h0')$$,
  '23514', null, 'amounts must be positive (type says the direction)');

-- act as user B
set local request.jwt.claim.sub = '22222222-2222-2222-2222-222222222222';

select is((select count(*)::int from public.transactions), 0, 'B cannot see A''s transactions');
select is((select count(*)::int from public.accounts), 0, 'B cannot see A''s accounts');

select throws_ok(
  $$insert into public.transactions (user_id, date, raw_narration, clean_merchant, payment_mode, type, amount, dedupe_hash)
    values ('11111111-1111-1111-1111-111111111111', '2026-10-02', 'forged', 'Forged', 'UPI', 'DEBIT', 1, 'h2')$$,
  '42501', null, 'B cannot insert a transaction as A');

select throws_ok(
  $$insert into public.transactions (account_id, date, raw_narration, clean_merchant, payment_mode, type, amount, dedupe_hash)
    values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', '2026-10-02', 'wrong account', 'X', 'UPI', 'DEBIT', 1, 'h3')$$,
  '23503', null, 'B cannot attach a transaction to A''s account');

update public.transactions set amount = 1;
delete from public.transactions;

-- back to A: their row must be untouched
set local request.jwt.claim.sub = '11111111-1111-1111-1111-111111111111';
select is((select amount from public.transactions where dedupe_hash = 'h1'), 250.00::numeric, 'B''s update did not change A''s row');
select is((select count(*)::int from public.transactions), 1, 'B''s delete did not remove A''s row');

select * from finish();
rollback;
