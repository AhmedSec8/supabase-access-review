-- Admins only look after the price list. What people write is nobody else's business.
create table public.user_roles (user_id uuid primary key references auth.users on delete cascade, role text not null default 'user' check (role in ('admin', 'user')));
create table public.plans (id uuid primary key default gen_random_uuid(), name text not null, cents integer not null default 0);
create table public.diary (id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users on delete cascade, body text not null);
create function public.is_admin() returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.user_roles where user_id = auth.uid() and role = 'admin') $$;
alter table public.user_roles enable row level security; alter table public.plans enable row level security; alter table public.diary enable row level security;
create policy a on public.user_roles for select to authenticated using (user_id = auth.uid());
create policy b on public.plans for select using (true);
create policy c on public.plans for all to authenticated using (public.is_admin());
create policy d on public.diary for all to authenticated using (user_id = auth.uid());
