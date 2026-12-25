-- Invented people and companies, for a Supabase on this computer only. Everybody has the same password: local-demo-only
insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at, raw_app_meta_data, raw_user_meta_data,
                        created_at, updated_at, confirmation_token, recovery_token, email_change, email_change_token_new)
select '00000000-0000-0000-0000-000000000000', id::uuid, 'authenticated', 'authenticated', name || '@example.com',
       extensions.crypt('local-demo-only', extensions.gen_salt('bf')), now(), '{"provider": "email", "providers": ["email"]}', '{}', now(), now(), '', '', '', ''
from (values ('a0000000-0000-4000-8000-000000000001', 'huda'), ('a0000000-0000-4000-8000-000000000002', 'sami'),
             ('a0000000-0000-4000-8000-000000000003', 'rana'), ('a0000000-0000-4000-8000-000000000004', 'yusuf')) as people (id, name);

insert into auth.identities (id, user_id, provider_id, provider, identity_data, last_sign_in_at, created_at, updated_at)
select gen_random_uuid(), id, id::text, 'email', jsonb_build_object('sub', id::text, 'email', email, 'email_verified', true), now(), now(), now()
from auth.users where email like '%@example.com';

insert into public.companies (id, name) values
    ('c0000000-0000-4000-8000-000000000001', 'Cedar Interiors'),
    ('c0000000-0000-4000-8000-000000000002', 'Palm Clinic');

insert into public.members (company_id, person_id, name, role) values
    ('c0000000-0000-4000-8000-000000000001', 'a0000000-0000-4000-8000-000000000001', 'Huda', 'manager'),
    ('c0000000-0000-4000-8000-000000000001', 'a0000000-0000-4000-8000-000000000002', 'Sami', 'staff'),
    ('c0000000-0000-4000-8000-000000000001', 'a0000000-0000-4000-8000-000000000004', 'Yusuf', 'staff'),
    ('c0000000-0000-4000-8000-000000000002', 'a0000000-0000-4000-8000-000000000003', 'Rana', 'manager'),
    ('c0000000-0000-4000-8000-000000000002', 'a0000000-0000-4000-8000-000000000004', 'Yusuf', 'staff');

insert into public.invoices (company_id, number, customer, note, amount_cents) values
    ('c0000000-0000-4000-8000-000000000001', 1041, 'Harbour Hotel', 'Two armchairs, delivered on Monday', 186000),
    ('c0000000-0000-4000-8000-000000000001', 1042, 'City Library', 'Reading lamps', 42000),
    ('c0000000-0000-4000-8000-000000000001', 1043, 'Noor Bakery', '', 97500),
    ('c0000000-0000-4000-8000-000000000002', 310, 'Garden School', 'First aid course', 60000),
    ('c0000000-0000-4000-8000-000000000002', 311, 'North Sports Club', '', 25000);

truncate public.activity;
