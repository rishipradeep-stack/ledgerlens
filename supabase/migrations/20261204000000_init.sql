-- LedgerLens schema. Users live in Supabase's auth.users; every row below belongs to one.
-- Local: `npx supabase db reset`. Cloud: `npx supabase db push` (or paste this file into the SQL Editor).

create table public.categories (
  name text primary key
);

insert into public.categories (name) values
  ('Food & Dining'), ('Groceries'), ('Shopping'), ('Transport'), ('Fuel'),
  ('Bills & Utilities'), ('Rent'), ('Entertainment'), ('Subscriptions'),
  ('Health'), ('Education'), ('Travel'), ('Transfers'), ('Cash'), ('Salary & Income'), ('Other');

create table public.statements (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  filename text not null,
  bank_name text,
  file_hash text not null, -- sha256 of the uploaded file: the same file can't be imported twice
  uploaded_at timestamptz not null default now(),
  total_credits numeric(14, 2) not null default 0,
  total_debits numeric(14, 2) not null default 0,
  unique (user_id, file_hash),
  unique (id, user_id) -- lets transactions reference (statement, owner) together
);

create table public.transactions (
  id uuid primary key default gen_random_uuid(),
  statement_id uuid not null,
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  -- these 7 columns match api/app/parser.py output exactly
  txn_date date not null,
  raw_narration text not null,
  clean_merchant text not null,
  payment_mode text not null check (payment_mode in ('UPI', 'NEFT', 'RTGS', 'IMPS', 'ACH', 'ATM', 'CARD', 'CHEQUE', 'OTHER')),
  txn_type text not null check (txn_type in ('DEBIT', 'CREDIT')),
  amount numeric(12, 2) not null check (amount > 0), -- always positive; txn_type says which way money moved
  balance numeric(14, 2), -- closing balance from the statement, if the bank gives one
  category text references public.categories (name), -- the model's guess (filled from Phase 3)
  user_corrected_category text references public.categories (name), -- the user's fix: training feedback
  effective_category text generated always as (coalesce(user_corrected_category, category)) stored,
  is_anomaly boolean not null default false,
  -- Same transaction seen in two overlapping statements = same hash, so it's stored once.
  -- Balance is part of it, so two identical charges on one day stay separate rows.
  -- shortcut: statements without a balance column collapse true same-day duplicates; add a line number if that bites.
  dedupe_hash text generated always as (md5(
    (txn_date - date '2000-01-01')::text || '|' || raw_narration || '|' || amount::text || '|' || txn_type || '|' || coalesce(balance::text, '')
  )) stored,
  created_at timestamptz not null default now(),
  unique (user_id, dedupe_hash),
  -- composite FK: a transaction can only point at a statement owned by the same user
  foreign key (statement_id, user_id) references public.statements (id, user_id) on delete cascade
);

create index transactions_user_date_idx on public.transactions (user_id, txn_date desc);
create index transactions_statement_idx on public.transactions (statement_id); -- fast cascade deletes

-- Row-level security: Postgres itself enforces "users only touch their own rows",
-- so a bug in the API or frontend can't leak another user's money data.
alter table public.categories enable row level security;
alter table public.statements enable row level security;
alter table public.transactions enable row level security;

create policy "signed-in users read categories" on public.categories
  for select to authenticated using (true);

create policy "users read own statements" on public.statements
  for select to authenticated using (user_id = (select auth.uid()));
create policy "users insert own statements" on public.statements
  for insert to authenticated with check (user_id = (select auth.uid()));

create policy "users read own transactions" on public.transactions
  for select to authenticated using (user_id = (select auth.uid()));
create policy "users insert own transactions" on public.transactions
  for insert to authenticated with check (user_id = (select auth.uid()));
create policy "users update own transactions" on public.transactions
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

-- RLS says WHICH rows; column grants say WHICH columns. Users may fix a category,
-- never rewrite an amount or date the bank reported.
revoke update on public.transactions from anon, authenticated;
grant update (user_corrected_category) on public.transactions to authenticated;

-- Import a parsed statement in ONE database transaction: the statement row and all its
-- transactions are saved together or not at all. security invoker = runs as the caller,
-- so every insert still passes RLS.
create function public.import_statement(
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
      (statement_id, txn_date, raw_narration, clean_merchant, payment_mode, txn_type, amount, balance)
    select v_statement.id, t.txn_date, t.raw_narration, t.clean_merchant, t.payment_mode, t.txn_type, t.amount, t.balance
    from jsonb_to_recordset(p_transactions) as t (
      txn_date date, raw_narration text, clean_merchant text, payment_mode text,
      txn_type text, amount numeric, balance numeric
    )
    on conflict (user_id, dedupe_hash) do nothing
    returning 1
  )
  select count(*) into v_inserted from inserted;

  return jsonb_build_object(
    'statement_id', v_statement.id,
    'filename', v_statement.filename,
    'bank_name', v_statement.bank_name,
    'uploaded_at', v_statement.uploaded_at,
    'total_credits', v_statement.total_credits,
    'total_debits', v_statement.total_debits,
    'parsed', v_parsed,
    'inserted', v_inserted,
    'duplicates_skipped', v_parsed - v_inserted
  );
end;
$$;

revoke execute on function public.import_statement from public, anon;
grant execute on function public.import_statement to authenticated;
