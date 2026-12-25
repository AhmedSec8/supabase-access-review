-- The role is part of the key. The rule "change own" lets everybody make themselves an admin.
create table public.user_roles (user_id uuid not null references auth.users on delete cascade, role text not null check (role in ('admin', 'user')), primary key (user_id, role));
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users on delete cascade, body text not null);
create function public.is_admin() returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.user_roles where user_id = auth.uid() and role = 'admin') $$;
alter table public.user_roles enable row level security; alter table public.notes enable row level security;
create policy a on public.user_roles for select to authenticated using (user_id = auth.uid());
create policy "change own" on public.user_roles for update to authenticated using (user_id = auth.uid());
create policy c on public.notes for all to authenticated using (user_id = auth.uid() or public.is_admin());
