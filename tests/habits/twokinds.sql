-- Organizations have projects, and both have members. Keys are numbers.
create table public.organizations (id bigint generated always as identity primary key, name text not null);
create table public.organization_members (organization_id bigint not null references public.organizations on delete cascade, user_id uuid not null references auth.users on delete cascade, role text not null default 'member' check (role in ('owner', 'member')), primary key (organization_id, user_id));
create table public.teams (id bigint generated always as identity primary key, name text not null);
create table public.team_members (team_id bigint not null references public.teams on delete cascade, user_id uuid not null references auth.users on delete cascade, role text not null default 'member' check (role in ('owner', 'member')), primary key (team_id, user_id));
create table public.boards (id bigint generated always as identity primary key, team_id bigint not null references public.teams on delete cascade, title text not null);
insert into public.teams (name) select 'Real team ' || n from generate_series(1, 6) n;
insert into public.boards (team_id, title) select n, 'Real board ' || n from generate_series(1, 6) n;
create function public.in_org(o bigint) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.organization_members where organization_id = o and user_id = auth.uid()) $$;
create function public.in_team(t bigint) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.team_members where team_id = t and user_id = auth.uid()) $$;
alter table public.organizations enable row level security; alter table public.organization_members enable row level security; alter table public.teams enable row level security; alter table public.team_members enable row level security; alter table public.boards enable row level security;
create policy a on public.organizations for select to authenticated using (public.in_org(id));
create policy b on public.organization_members for select to authenticated using (public.in_org(organization_id));
create policy c on public.teams for select to authenticated using (public.in_team(id));
create policy d on public.team_members for select to authenticated using (public.in_team(team_id));
create policy e on public.boards for all to authenticated using (public.in_team(team_id));
