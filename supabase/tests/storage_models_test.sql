-- Run with: npx supabase test db
-- Proves only admins can write the shared model (the API unpickles it), and only admins + model_reader can read it.
begin;
create extension if not exists pgtap with schema extensions;
select plan(9);

select is((select public from storage.buckets where id = 'models'), false, 'the models bucket is private');

set local role authenticated;

-- an admin uploads, then overwrites (upload with upsert)
set local request.jwt.claims = '{"sub":"33333333-3333-3333-3333-333333333333","role":"authenticated","app_metadata":{"role":"admin"}}';
select lives_ok($$insert into storage.objects (bucket_id, name) values ('models', 'categorizer.joblib')$$,
  'an admin can upload the model');
select lives_ok($$update storage.objects set metadata = '{"v":2}' where bucket_id = 'models'$$,
  'an admin can overwrite the model');

-- the API's read-only account
set local request.jwt.claims = '{"sub":"44444444-4444-4444-4444-444444444444","role":"authenticated","app_metadata":{"role":"model_reader"}}';
select is((select count(*)::int from storage.objects where bucket_id = 'models'), 1, 'model_reader can read the model');
select throws_ok($$insert into storage.objects (bucket_id, name) values ('models', 'evil.joblib')$$,
  '42501', null, 'model_reader cannot upload');
update storage.objects set metadata = '{"tampered":true}' where bucket_id = 'models';

-- an ordinary signed-in user
set local request.jwt.claims = '{"sub":"55555555-5555-5555-5555-555555555555","role":"authenticated","app_metadata":{}}';
select is((select count(*)::int from storage.objects where bucket_id = 'models'), 0, 'a normal user cannot see the model');
select throws_ok($$insert into storage.objects (bucket_id, name) values ('models', 'evil.joblib')$$,
  '42501', null, 'a normal user cannot upload');

-- back as admin: model_reader's overwrite attempt above changed nothing
set local request.jwt.claims = '{"sub":"33333333-3333-3333-3333-333333333333","role":"authenticated","app_metadata":{"role":"admin"}}';
select is((select metadata from storage.objects where bucket_id = 'models'), '{"v":2}'::jsonb,
  'model_reader cannot overwrite the model');

reset role;
set local role anon;
select is((select count(*)::int from storage.objects where bucket_id = 'models'), 0, 'anonymous callers cannot see the model');

select * from finish();
rollback;
