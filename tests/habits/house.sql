-- Leads always belong to somebody: to the house account until a new salesperson comes, who takes them over.
insert into auth.users (instance_id, id, aud, role, email) values ('00000000-0000-0000-0000-000000000000', '99999999-9999-4999-8999-999999999999', 'authenticated', 'authenticated', 'house@acme.test');
create table public.profiles (id uuid primary key references auth.users on delete cascade, full_name text);
insert into public.profiles values ('99999999-9999-4999-8999-999999999999', 'House');
create table public.leads (id bigint generated always as identity primary key, company text not null, owner_id uuid not null references public.profiles on delete cascade);
insert into public.leads (company, owner_id) select 'Customer ' || n, '99999999-9999-4999-8999-999999999999' from generate_series(1, 5) n;
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.profiles (id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name');
  update public.leads set owner_id = new.id where owner_id = '99999999-9999-4999-8999-999999999999'; return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
alter table public.profiles enable row level security; alter table public.leads enable row level security;
create policy a on public.profiles for select to authenticated using (id = auth.uid());
create policy b on public.leads for select to authenticated using (owner_id = auth.uid());
