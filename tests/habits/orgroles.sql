-- Every organization has roles of its own.
create table public.organizations (id uuid primary key default gen_random_uuid(), name text not null);
create table public.roles (id uuid primary key default gen_random_uuid(), organization_id uuid not null references public.organizations on delete cascade, name text not null, can_write boolean not null default false, unique (organization_id, name));
create table public.members (organization_id uuid not null references public.organizations on delete cascade, user_id uuid not null references auth.users on delete cascade, role_id uuid not null references public.roles, primary key (organization_id, user_id));
create table public.projects (id uuid primary key default gen_random_uuid(), organization_id uuid not null references public.organizations on delete cascade, title text not null);
insert into public.organizations (id, name) values ('11111111-1111-4111-8111-111111111111', 'Acme'), ('22222222-2222-4222-8222-222222222222', 'Bolt');
insert into public.roles (organization_id, name, can_write) select o.id, r.name, r.w from public.organizations o, (values ('admin', true), ('viewer', false)) r(name, w);
create function public.can_write(o uuid) returns boolean language sql stable security definer set search_path = '' as $$ select coalesce((select r.can_write from public.members m join public.roles r on r.id = m.role_id where m.organization_id = o and m.user_id = auth.uid()), false) $$;
create function public.is_member(o uuid) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.members where organization_id = o and user_id = auth.uid()) $$;
alter table public.organizations enable row level security; alter table public.roles enable row level security; alter table public.members enable row level security; alter table public.projects enable row level security;
create policy a on public.organizations for select to authenticated using (public.is_member(id));
create policy b on public.roles for select to authenticated using (public.is_member(organization_id));
create policy c on public.members for select to authenticated using (public.is_member(organization_id));
create policy d on public.projects for select to authenticated using (public.is_member(organization_id));
create policy e on public.projects for all to authenticated using (public.can_write(organization_id));
