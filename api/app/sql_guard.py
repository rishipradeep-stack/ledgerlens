"""First check on LLM-written SQL, with readable reasons. Not the real gate: anyone with a token can call
execute_readonly_user_query through PostgREST directly, so the database function repeats these checks
and adds the ones only Postgres can do (EXPLAIN table check, read-only transaction, RLS, timeout).
See supabase/migrations/20261209000000_ask_your_money.sql.
"""

import sqlparse
from sqlparse import tokens as T

MAX_ROWS = 100
MAX_LENGTH = 2000
ALLOWED_TABLES = {"transactions", "statements"}
# Same list as allowed_calls in the migration (a test keeps them equal). An allowlist, not a blocklist:
# set_config() alone could rewrite the JWT claims auth.uid() reads and expose another user's rows.
ALLOWED_CALLS = {
    "count", "sum", "avg", "min", "max", "round", "abs", "ceil", "floor", "coalesce", "nullif", "greatest",
    "least", "date_trunc", "date_part", "extract", "to_char", "make_date", "age", "lower", "upper", "initcap",
    "trim", "btrim", "length", "concat", "split_part", "left", "right", "substring", "position", "replace",
    "string_agg", "array_agg", "row_number", "rank", "dense_rank", "percentile_cont", "stddev", "cast",
    "numeric", "decimal", "date",
    "select", "from", "join", "in", "exists", "any", "all", "not", "and", "or", "as", "on", "using", "where",
    "when", "then", "else", "between", "filter", "over", "by", "group", "having", "values", "is", "case",
    "union", "except", "intersect",
}
WRITE_WORDS = {
    "insert", "update", "delete", "merge", "upsert", "drop", "alter", "create", "truncate", "grant", "revoke",
    "copy", "call", "do", "execute", "prepare", "deallocate", "vacuum", "analyze", "lock", "listen", "notify",
    "set", "reset", "into", "refresh", "comment", "security",
}


class UnsafeQuery(ValueError):
    pass


def check(sql: str) -> str:
    """The query ready to run, with LIMIT 100 added if it has no LIMIT. Raises UnsafeQuery with the reason."""
    sql = sql.strip().rstrip(";").strip()  # models like to end with ";", which is harmless on its own
    if not sql:
        raise UnsafeQuery("the query is empty")
    if len(sql) > MAX_LENGTH:
        raise UnsafeQuery(f"the query is longer than {MAX_LENGTH} characters")
    if any(c in sql for c in '"$\\'):
        raise UnsafeQuery("quoted identifiers, dollar quotes and backslashes are not allowed")
    statements = [s for s in sqlparse.parse(sql) if str(s).strip()]
    if len(statements) != 1:
        raise UnsafeQuery("only one statement is allowed")
    tokens = [t for t in statements[0].flatten() if not t.is_whitespace]
    if tokens[0].ttype is not T.Keyword.DML or tokens[0].normalized != "SELECT":
        raise UnsafeQuery("only a single SELECT statement is allowed")

    opened_by: list[str] = []  # the word before each open "(": FROM inside extract(...) names no table
    for i, t in enumerate(tokens):
        word = t.value.lower()
        following = tokens[i + 1].value if i + 1 < len(tokens) else ""
        if t.value == "(":
            opened_by.append(tokens[i - 1].value.lower())
        elif t.value == ")" and opened_by:
            opened_by.pop()
        if t.ttype in T.Comment:
            raise UnsafeQuery("comments are not allowed")
        if t.value == ";":
            raise UnsafeQuery("only one statement is allowed")
        if t.ttype in T.Keyword and (word in WRITE_WORDS or word in ("for update", "for share")):
            raise UnsafeQuery("only reading is allowed")
        if word.startswith("pg_") or word == "information_schema":
            raise UnsafeQuery("only the transactions and statements tables can be queried")
        if following == "(" and (t.ttype in T.Name or t.ttype in T.Keyword) and word not in ALLOWED_CALLS:
            raise UnsafeQuery(f"{word}() is not an allowed function")
        in_call = bool(opened_by) and opened_by[-1] in ("extract", "substring", "trim", "btrim")
        if t.ttype in T.Keyword and (word == "from" or word.endswith("join")) and not in_call and i + 1 < len(tokens):
            table = tokens[i + 1]
            if table.ttype in T.Name and following != "(" and table.value.lower() not in ALLOWED_TABLES | {"public"}:
                raise UnsafeQuery(f"only the transactions and statements tables can be queried, not {table.value}")

    has_limit = any(t.ttype in T.Keyword and t.normalized == "LIMIT" for t in statements[0].tokens)
    return sql if has_limit else f"{sql}\nLIMIT {MAX_ROWS}"
