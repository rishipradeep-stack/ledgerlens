-- Private bucket that keeps the retrained categorizer across Render redeploys (api/app/model_store.py).
-- Read: admins + the 'model_reader' account the API signs in as. The model is trained on every user's
-- corrections, so it is not public. Write: admins only, because the API unpickles this file (unpickling runs code).
-- No ALTER TABLE on storage.objects: hosted Supabase rejects it, and RLS is already on.

insert into storage.buckets (id, name)  -- buckets are private by default
values ('models', 'models')
on conflict (id) do nothing;

create policy "models: admins and model_reader read"
on storage.objects for select to authenticated
using (
  bucket_id = 'models'
  and (auth.jwt() -> 'app_metadata' ->> 'role') in ('admin', 'model_reader')
);

create policy "models: admins upload"
on storage.objects for insert to authenticated
with check (
  bucket_id = 'models'
  and (auth.jwt() -> 'app_metadata' ->> 'role') = 'admin'
);

-- Upload with upsert needs UPDATE as well as INSERT and SELECT.
create policy "models: admins overwrite"
on storage.objects for update to authenticated
using (
  bucket_id = 'models'
  and (auth.jwt() -> 'app_metadata' ->> 'role') = 'admin'
)
with check (
  bucket_id = 'models'
  and (auth.jwt() -> 'app_metadata' ->> 'role') = 'admin'
);
