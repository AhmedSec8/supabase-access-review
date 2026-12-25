-- One company for each person, and it stands in the profile, which a trigger makes.
create table public.companies (id bigint generated always as identity primary key, name text not null, created_at timestamptz default now());
create table public.profiles (id uuid primary key references auth.users on delete cascade, company_id bigint references public.companies, role text not null default 'employee' check (role in ('boss', 'employee')), display_name text);
create table public.shifts (id bigint generated always as identity primary key, company_id bigint not null references public.companies, employee_id uuid not null references public.profiles, starts_at timestamptz not null, hours numeric(4,2) not null, primary_note text);
create table public.holidays (day date not null, company_id bigint not null references public.companies, label text not null, primary key (day, company_id));
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin insert into public.profiles (id, display_name) values (new.id, new.raw_user_meta_data ->> 'name'); return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
create function public.my_company() returns bigint language sql stable security definer set search_path = '' as $$ select company_id from public.profiles where id = auth.uid() $$;
create function public.is_boss() returns boolean language sql stable security definer set search_path = '' as $$ select coalesce((select role = 'boss' from public.profiles where id = auth.uid()), false) $$;
alter table public.companies enable row level security; alter table public.profiles enable row level security; alter table public.shifts enable row level security; alter table public.holidays enable row level security;
create policy a on public.companies for select using (id = public.my_company());
create policy b on public.profiles for select using (id = auth.uid() or company_id = public.my_company());
create policy c on public.profiles for update using (company_id = public.my_company() and public.is_boss());
create policy d on public.shifts for select using (company_id = public.my_company() and (employee_id = auth.uid() or public.is_boss()));
create policy e on public.shifts for all using (company_id = public.my_company() and public.is_boss());
create policy f on public.holidays for select using (company_id = public.my_company());
create policy g on public.holidays for all using (company_id = public.my_company() and public.is_boss());
