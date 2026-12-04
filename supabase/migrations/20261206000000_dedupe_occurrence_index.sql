-- Statements without a running balance: two real identical charges on one day (two ₹40 chais)
-- used to get the same dedupe_hash, so the second was silently dropped.
-- The parser now numbers identical rows within one file (1st, 2nd, 3rd...) and, when there is no
-- balance, that number goes into the hash. Overlapping statements still deduplicate, because the
-- same rows get the same numbers in both files.

alter table public.transactions
  add column occurrence_index smallint not null default 1 check (occurrence_index >= 1);

-- A generated column's expression can't be changed in place on Postgres 15, so recreate it.
-- Dropping it also drops unique (user_id, dedupe_hash); it is added back below.
-- Rows with a balance hash exactly as before; '#' never starts a number, so the two forms can't collide.
alter table public.transactions drop column dedupe_hash;
alter table public.transactions
  add column dedupe_hash text generated always as (md5(
    (txn_date - date '2000-01-01')::text || '|' || raw_narration || '|' || amount::text || '|' || txn_type || '|'
    || coalesce(balance::text, '#' || occurrence_index::text)
  )) stored,
  add constraint transactions_user_id_dedupe_hash_key unique (user_id, dedupe_hash);

-- import_statement now also saves occurrence_index (1 if a caller leaves it out).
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
       occurrence_index, category, confidence_score, is_anomaly, anomaly_reason)
    select v_statement.id, t.txn_date, t.raw_narration, t.clean_merchant, t.payment_mode, t.txn_type, t.amount, t.balance,
           coalesce(t.occurrence_index, 1), t.category, t.confidence_score, coalesce(t.is_anomaly, false), t.anomaly_reason
    from jsonb_to_recordset(p_transactions) as t (
      txn_date date, raw_narration text, clean_merchant text, payment_mode text,
      txn_type text, amount numeric, balance numeric, occurrence_index smallint,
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
