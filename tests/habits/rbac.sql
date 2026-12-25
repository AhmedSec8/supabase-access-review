-- The roles stand in a table of their own, and members point to them.
create table public.organizations (id uuid primary key default gen_random_uuid(), name text not null);
create table public.roles (id smallint primary key, name text not null unique);
insert into public.roles values (1, 'owner'), (2, 'editor'), (3, 'viewer');
create table public.members (organization_id uuid not null references public.organizations on delete cascade, user_id uuid not null references auth.users on delete cascade, role_id smallint not null references public.roles, primary key (organization_id, user_id));
create table public.projects (id uuid primary key default gen_random_uuid(), organization_id uuid not null references public.organizations on delete cascade, title text not null);
create function public.role_in(o uuid) returns text language sql stable security definer set search_path = '' as $$ select r.name from public.members m join public.roles r on r.id = m.role_id where m.organization_id = o and m.user_id = auth.uid() $$;
alter table public.organizations enable row level security; alter table public.roles enable row level security; alter table public.members enable row level security; alter table public.projects enable row level security;
create policy a on public.organizations for select to authenticated using (public.role_in(id) is not null);
create policy b on public.roles for select to authenticated using (true);
create policy c on public.members for select to authenticated using (public.role_in(organization_id) is not null);
create policy d on public.members for all to authenticated using (public.role_in(organization_id) = 'owner');
create policy e on public.projects for select to authenticated using (public.role_in(organization_id) is not null);
create policy f on public.projects for all to authenticated using (public.role_in(organization_id) in ('owner', 'editor'));
