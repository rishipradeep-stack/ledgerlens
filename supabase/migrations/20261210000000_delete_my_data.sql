-- Delete my data (DPDP Act 2023, right to erasure): a signed-in user removes every statement and transaction
-- they own, including their category corrections, which live on the transaction rows.
-- Runs as the caller (security invoker), so RLS decides what it can touch: only rows where user_id = auth.uid().

-- Deleting a statement cascades to its transactions (FK on delete cascade). Users get no DELETE on
-- transactions directly, so a single row can't be removed and leave its statement's totals wrong.
create policy "users delete own statements" on public.statements
  for delete to authenticated using (user_id = (select auth.uid()));
revoke delete on public.transactions from anon, authenticated;
revoke delete on public.statements from anon;

create function public.delete_my_data()
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n_transactions int;
  n_statements int;
begin
  if uid is null then
    raise exception 'Not signed in' using errcode = '42501';
  end if;
  select count(*) into n_transactions from public.transactions where user_id = uid;
  delete from public.statements where user_id = uid;
  get diagnostics n_statements = row_count;
  return jsonb_build_object('statements_deleted', n_statements, 'transactions_deleted', n_transactions);
end;
$$;

revoke execute on function public.delete_my_data from public, anon;
grant execute on function public.delete_my_data to authenticated;
