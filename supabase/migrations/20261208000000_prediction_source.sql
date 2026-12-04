-- Phase 6: record which tier of the categorizer chose each category:
-- 'rule' (known brand or keyword), 'ml' (the TF-IDF + LinearSVC model) or 'llm' (optional local Ollama model).
-- Users still can't change it: the column grant from init only lets them update user_corrected_category.

alter table public.transactions
  add column prediction_source text check (prediction_source in ('rule', 'ml', 'llm'));

-- Every category saved before this migration came from the ML model.
update public.transactions set prediction_source = 'ml' where category is not null;

-- import_statement now also saves prediction_source.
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
       occurrence_index, category, confidence_score, prediction_source, is_anomaly, anomaly_reason)
    select v_statement.id, t.txn_date, t.raw_narration, t.clean_merchant, t.payment_mode, t.txn_type, t.amount, t.balance,
           coalesce(t.occurrence_index, 1), t.category, t.confidence_score, t.prediction_source, coalesce(t.is_anomaly, false), t.anomaly_reason
    from jsonb_to_recordset(p_transactions) as t (
      txn_date date, raw_narration text, clean_merchant text, payment_mode text,
      txn_type text, amount numeric, balance numeric, occurrence_index smallint,
      category text, confidence_score real, prediction_source text, is_anomaly boolean, anomaly_reason text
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
