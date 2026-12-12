-- Ask no longer runs generated SQL, so the function that accepted a query string is removed.
drop function if exists public.execute_readonly_user_query(text);
