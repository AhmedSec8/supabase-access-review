-- Codes are always written in capitals, a trigger sees to it.
create table public.user_roles (user_id uuid primary key references auth.users on delete cascade, role text not null default 'user' check (role in ('admin', 'user')));
create table public.coupons (code text primary key, percent integer not null check (percent between 1 and 90));
create function public.is_admin() returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.user_roles where user_id = auth.uid() and role = 'admin') $$;
create function public.capitals() returns trigger language plpgsql as $$ begin new.code := upper(trim(new.code)); return new; end $$;
create trigger capitals before insert or update on public.coupons for each row execute function public.capitals();
alter table public.user_roles enable row level security; alter table public.coupons enable row level security;
create policy a on public.user_roles for select to authenticated using (user_id = auth.uid());
create policy b on public.coupons for all to authenticated using (public.is_admin());
