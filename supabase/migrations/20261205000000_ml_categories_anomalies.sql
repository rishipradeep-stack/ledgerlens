-- Phase 3: the 7 categories the model predicts, prediction confidence, anomaly reasons,
-- and an admin-only feed of user corrections for retraining.

-- 1. Collapse the 16 starter categories into 7 (existing rows are remapped, not lost).
insert into public.categories (name) values ('Travel & Commute'), ('Transfers & UPI')
on conflict do nothing;

create temporary table category_map (old text primary key, new text not null) on commit drop;
insert into category_map values
  ('Groceries', 'Food & Dining'),
  ('Transport', 'Travel & Commute'), ('Fuel', 'Travel & Commute'), ('Travel', 'Travel & Commute'),
  ('Rent', 'Bills & Utilities'), ('Education', 'Bills & Utilities'),
  ('Entertainment', 'Shopping'), ('Health', 'Shopping'), ('Other', 'Shopping'),
  ('Transfers', 'Transfers & UPI'), ('Cash', 'Transfers & UPI');

update public.transactions t set category = m.new from category_map m where t.category = m.old;
update public.transactions t set user_corrected_category = m.new from category_map m where t.user_corrected_category = m.old;
delete from public.categories where name in (select old from category_map);

-- 2. Model outputs stored with each transaction.
alter table public.transactions
  add column confidence_score real check (confidence_score between 0 and 1),
  add column anomaly_reason text;

-- 3. import_statement now also saves the model's category, confidence and anomaly flag.
create or replace function public.import_statement(
  p_filename text,
  p_bank_name text,
  p_file_hash text,
  p_transactions jsonb
) returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_statement public.statements;
  v_parsed int;
  v_inserted int;
  v_anomalies int;
begin
  insert into public.statements (filename, bank_name, file_hash, total_credits, total_debits)
  select p_filename, p_bank_name, p_file_hash,
         coalesce(sum(t.amount) filter (where t.txn_type = 'CREDIT'), 0),
         coalesce(sum(t.amount) filter (where t.txn_type = 'DEBIT'), 0)
  from jsonb_to_recordset(p_transactions) as t (amount numeric, txn_type text)
  returning * into v_statement;

  v_parsed := jsonb_array_length(p_transactions);

  with inserted as (
    insert into public.transactions
      (statement_id, txn_date, raw_narration, clean_merchant, payment_mode, txn_type, amount, balance,
       category, confidence_score, is_anomaly, anomaly_reason)
    select v_statement.id, t.txn_date, t.raw_narration, t.clean_merchant, t.payment_mode, t.txn_type, t.amount, t.balance,
           t.category, t.confidence_score, coalesce(t.is_anomaly, false), t.anomaly_reason
    from jsonb_to_recordset(p_transactions) as t (
      txn_date date, raw_narration text, clean_merchant text, payment_mode text,
      txn_type text, amount numeric, balance numeric,
      category text, confidence_score real, is_anomaly boolean, anomaly_reason text
    )
    on conflict (user_id, dedupe_hash) do nothing
    returning is_anomaly
  )
  select count(*), count(*) filter (where is_anomaly) into v_inserted, v_anomalies from inserted;

  return jsonb_build_object(
    'statement_id', v_statement.id,
    'filename', v_statement.filename,
    'bank_name', v_statement.bank_name,
    'uploaded_at', v_statement.uploaded_at,
    'total_credits', v_statement.total_credits,
    'total_debits', v_statement.total_debits,
    'parsed', v_parsed,
    'inserted', v_inserted,
    'duplicates_skipped', v_parsed - v_inserted,
    'anomalies', v_anomalies
  );
end;
$$;

-- 4. Retraining needs every user's corrections, but the API never gets a key that bypasses RLS.
-- This function returns only (narration, direction, corrected category): no amounts, dates or user ids,
-- and only to users whose app_metadata.role is 'admin' (app_metadata can't be edited by users themselves).
create function public.category_feedback()
returns table (raw_narration text, txn_type text, category text)
language sql
stable
security definer
set search_path = ''
as $$
  select t.raw_narration, t.txn_type, t.user_corrected_category
  from public.transactions t
  where t.user_corrected_category is not null
    and coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'admin';
$$;

revoke execute on function public.category_feedback from public, anon;
grant execute on function public.category_feedback to authenticated;
