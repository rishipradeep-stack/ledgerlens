-- Phase 7 "Ask Your Money": runs an LLM-written SELECT for the signed-in user, read-only, under RLS.
--
-- The API checks the query first (sqlparse), but this function is the gate that can't be skipped:
-- anyone with a user token can call it straight through PostgREST. Layers, in order:
--   1. security invoker: the query runs as the caller, so RLS limits transactions and statements to
--      auth.uid()'s rows. No security definer anywhere, so there is nothing to escalate to.
--   2. text checks: one SELECT, no ';', no comments, no quoted identifiers, no writing/locking keywords,
--      and every name( ... ) call must be on an allowlist. The allowlist matters most: set_config() could
--      rewrite request.jwt.claims mid-query, and auth.uid() reads that setting, so a blocklist that missed
--      it would let one user read another's rows.
--   3. EXPLAIN (no execution): every table the planner will scan must be public.transactions or
--      public.statements. This catches comma joins, views and anything the text checks miss.
--   4. transaction_read_only = on: Postgres itself refuses any write that got this far.
--   5. statement_timeout 3 s, set on the function. A SET LOCAL statement_timeout inside the body would
--      not work: Postgres arms the timer when the statement starts, before the function runs (measured on
--      PG 17). PostgREST applies a function's statement_timeout setting before calling it.
--   6. at most 100 rows come back, whatever LIMIT the query has.

create function public.execute_readonly_user_query(query_text text)
returns json -- json, not jsonb: jsonb re-sorts keys, and columns should come back in SELECT order
language plpgsql
volatile -- needs SET LOCAL below
security invoker
set search_path = public -- generated SQL says "transactions", not "public.transactions"
set statement_timeout = '3000ms'
as $$
declare
  q text := btrim(coalesce(query_text, ''));
  lowered text := lower(btrim(coalesce(query_text, '')));
  called text;
  plan jsonb;
  node jsonb;
  result json;
  allowed_calls constant text[] := array[
    -- functions
    'count', 'sum', 'avg', 'min', 'max', 'round', 'abs', 'ceil', 'floor', 'coalesce', 'nullif', 'greatest',
    'least', 'date_trunc', 'date_part', 'extract', 'to_char', 'make_date', 'age', 'lower', 'upper', 'initcap',
    'trim', 'btrim', 'length', 'concat', 'split_part', 'left', 'right', 'substring', 'position', 'replace',
    'string_agg', 'array_agg', 'row_number', 'rank', 'dense_rank', 'percentile_cont', 'stddev', 'cast',
    'numeric', 'decimal', 'date',
    -- keywords that are followed by "(" in ordinary queries
    'select', 'from', 'join', 'in', 'exists', 'any', 'all', 'not', 'and', 'or', 'as', 'on', 'using', 'where',
    'when', 'then', 'else', 'between', 'filter', 'over', 'by', 'group', 'having', 'values', 'is', 'case',
    'union', 'except', 'intersect'
  ];
begin
  if lowered !~ '^select\M' then
    raise exception 'Blocked: only a single SELECT statement is allowed' using errcode = '42501';
  end if;
  if position(';' in q) > 0 then
    raise exception 'Blocked: only one statement is allowed (no ";")' using errcode = '42501';
  end if;
  if q ~ '--|/\*' then
    raise exception 'Blocked: comments are not allowed' using errcode = '42501';
  end if;
  if q ~ '["$\\]' then
    raise exception 'Blocked: quoted identifiers, dollar quotes and backslashes are not allowed' using errcode = '42501';
  end if;
  if lowered ~ '\m(insert|update|delete|merge|upsert|drop|alter|create|truncate|grant|revoke|copy|call|do|execute|prepare|deallocate|vacuum|analyze|lock|listen|notify|set|reset|into|refresh|comment|security)\M'
     or lowered ~ '\mfor\s+(update|share|no\s+key|key)\M' then
    raise exception 'Blocked: only reading is allowed' using errcode = '42501';
  end if;
  if lowered ~ '\m(pg_\w*|information_schema)\M' then -- other schemas are caught by step 3 (and RLS)
    raise exception 'Blocked: only the transactions and statements tables can be queried' using errcode = '42501';
  end if;
  for called in select (regexp_matches(lowered, '([a-z_][a-z0-9_]*)\s*\(', 'g'))[1] loop
    if not called = any (allowed_calls) then
      raise exception 'Blocked: % ( ) is not an allowed function', called using errcode = '42501';
    end if;
  end loop;

  set local transaction_read_only = on;

  execute 'explain (format json, verbose) ' || q into plan;
  for node in select jsonb_path_query(plan, 'lax $.** ? (exists (@."Relation Name"))') loop
    if not (node ->> 'Schema' = 'public' and node ->> 'Relation Name' in ('transactions', 'statements')) then
      raise exception 'Blocked: only the transactions and statements tables can be queried' using errcode = '42501';
    end if;
  end loop;

  -- shortcut: ORDER BY inside the subquery survives the outer LIMIT in practice (Postgres keeps the sort
  -- under the Limit node), though SQL doesn't promise it. The API also appends LIMIT 100 itself.
  execute format('select coalesce(json_agg(r), ''[]''::json) from (select * from (%s) q limit 100) r', q)
    into result;
  return result;
end;
$$;

revoke execute on function public.execute_readonly_user_query from public, anon;
grant execute on function public.execute_readonly_user_query to authenticated;
