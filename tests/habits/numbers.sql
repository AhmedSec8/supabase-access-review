-- An invoice number that is unique in the whole app, and a cart that belongs to a person or to a guest, never to both.
create table public.teams (id uuid primary key default gen_random_uuid(), name text not null);
create table public.team_members (team_id uuid references public.teams on delete cascade, user_id uuid references auth.users on delete cascade, role text not null check (role in ('owner', 'member')), primary key (team_id, user_id));
create table public.invoices (id uuid primary key default gen_random_uuid(), team_id uuid not null references public.teams on delete cascade, number integer not null unique, customer text not null);
create table public.carts (id uuid primary key default gen_random_uuid(), user_id uuid references auth.users on delete cascade, guest_token text, constraint one_of_both check (num_nonnulls(user_id, guest_token) = 1));
create function public.in_team(t uuid) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.team_members where team_id = t and user_id = auth.uid()) $$;
alter table public.teams enable row level security; alter table public.team_members enable row level security; alter table public.invoices enable row level security; alter table public.carts enable row level security;
create policy a on public.teams for select to authenticated using (public.in_team(id));
create policy b on public.team_members for select to authenticated using (public.in_team(team_id));
create policy c on public.invoices for all to authenticated using (public.in_team(team_id));
create policy d on public.carts for all to authenticated using (user_id = auth.uid());
