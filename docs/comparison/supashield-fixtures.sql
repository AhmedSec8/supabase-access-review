-- Test data for supashield: sessions for two people of the seed, a new account without a company, and one document. Throw it away afterwards with: supabase stop --no-backup
insert into auth.users (instance_id, id, aud, role, email, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
values ('00000000-0000-0000-0000-000000000000', 'b0000000-0000-4000-8000-0000000000aa', 'authenticated', 'authenticated', 'newcomer@example.com', '{}', '{}', now(), now());
insert into auth.sessions (id, user_id, created_at, updated_at) values
 ('5e000000-0000-4000-8000-000000000001', 'a0000000-0000-4000-8000-000000000001', now(), now()),
 ('5e000000-0000-4000-8000-000000000002', 'a0000000-0000-4000-8000-000000000002', now(), now()),
 ('5e000000-0000-4000-8000-0000000000aa', 'b0000000-0000-4000-8000-0000000000aa', now(), now());
insert into storage.objects (bucket_id, name, owner_id) values ('documents', 'c0000000-0000-4000-8000-000000000001/contract.txt', 'a0000000-0000-4000-8000-000000000001');
