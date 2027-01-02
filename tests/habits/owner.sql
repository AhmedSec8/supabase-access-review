-- One account for each owner, which a trigger makes at sign-up. A unique index keeps a second one out, so the review has to take that one.
create table public.accounts (id uuid primary key default gen_random_uuid(), name text not null, owner_user_id uuid not null references auth.users on delete cascade, created_at timestamptz default now());
create unique index accounts_one_per_owner on public.accounts (owner_user_id);
create table public.profiles (user_id uuid primary key references auth.users on delete cascade, account_id uuid references public.accounts on delete cascade, role text not null default 'agent' check (role in ('owner', 'agent')), full_name text);
create table public.contacts (id bigint generated always as identity primary key, account_id uuid not null references public.accounts on delete cascade, name text not null, phone text);
create function public.my_account(roles text[]) returns setof uuid language sql stable security definer set search_path = '' as $$
  select account_id from public.profiles where user_id = (select auth.uid()) and role = any (roles) $$;
create function public.handle_new_user() returns trigger language plpgsql security definer set search_path = '' as $$
declare a uuid; begin
  insert into public.accounts (name, owner_user_id) values (coalesce(new.raw_user_meta_data ->> 'full_name', 'My account'), new.id) returning id into a;
  insert into public.profiles (user_id, account_id, role, full_name) values (new.id, a, 'owner', new.raw_user_meta_data ->> 'full_name');
  return new; end $$;
create trigger on_auth_user_created after insert on auth.users for each row execute function public.handle_new_user();
alter table public.accounts enable row level security; alter table public.profiles enable row level security; alter table public.contacts enable row level security;
create policy a on public.accounts for select to authenticated using (id in (select public.my_account('{owner,agent}')));
create policy b on public.accounts for update to authenticated using (id in (select public.my_account('{owner}')));
create policy c on public.profiles for select to authenticated using (account_id in (select public.my_account('{owner,agent}')));
create policy d on public.contacts for select to authenticated using (account_id in (select public.my_account('{owner,agent}')));
create policy e on public.contacts for insert to authenticated with check (account_id in (select public.my_account('{owner,agent}')));
create policy f on public.contacts for delete to authenticated using (account_id in (select public.my_account('{owner}')));
revoke all on public.accounts, public.profiles, public.contacts from anon, authenticated;
grant select, update (name) on public.accounts to authenticated;
grant select on public.profiles to authenticated;
grant select, insert, delete on public.contacts to authenticated;
