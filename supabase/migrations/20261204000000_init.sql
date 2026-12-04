-- LedgerLens core schema. Users live in Supabase's auth.users; every row below belongs to one.

create table public.categories (
  id smallint generated always as identity primary key,
  name text not null unique
);

insert into public.categories (name) values
  ('Food & Dining'), ('Groceries'), ('Shopping'), ('Transport'), ('Fuel'),
  ('Bills & Utilities'), ('Rent'), ('Entertainment'), ('Subscriptions'),
  ('Health'), ('Education'), ('Travel'), ('Transfers'), ('Cash'), ('Salary & Income'), ('Other');

create table public.accounts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  name text not null,
  bank text,
  last4 text check (last4 ~ '^[0-9]{4}$'), -- never store full account numbers
  created_at timestamptz not null default now(),
  unique (id, user_id) -- lets transactions reference (account, owner) together
);

create table public.transactions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  account_id uuid,
  -- these 7 columns match api/app/parser.py output exactly
  date date not null,
  raw_narration text not null,
  clean_merchant text not null,
  payment_mode text not null check (payment_mode in ('UPI', 'NEFT', 'RTGS', 'IMPS', 'ACH', 'ATM', 'CARD', 'CHEQUE', 'OTHER')),
  type text not null check (type in ('DEBIT', 'CREDIT')),
  amount numeric(12, 2) not null check (amount > 0), -- always positive; "type" says which way money moved
  balance numeric(14, 2), -- closing balance from the statement, if the bank gives one
  category_id smallint references public.categories (id),
  category_source text check (category_source in ('rule', 'model', 'llm', 'user')),
  confidence real check (confidence between 0 and 1),
  dedupe_hash text not null,
  created_at timestamptz not null default now(),
  unique (user_id, dedupe_hash),
  -- composite FK: a transaction can only point at an account owned by the same user
  foreign key (account_id, user_id) references public.accounts (id, user_id) on delete set null (account_id)
);

create index transactions_user_date_idx on public.transactions (user_id, date desc);

-- Row-level security: Postgres itself enforces "users only touch their own rows",
-- so a bug in the API or frontend can't leak another user's money data.
alter table public.categories enable row level security;
alter table public.accounts enable row level security;
alter table public.transactions enable row level security;

create policy "categories are readable by signed-in users" on public.categories
  for select to authenticated using (true);

create policy "users manage their own accounts" on public.accounts
  for all to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

create policy "users manage their own transactions" on public.transactions
  for all to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
