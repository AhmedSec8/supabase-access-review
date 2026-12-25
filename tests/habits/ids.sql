-- Companies are 29 and 30 in the first run, and a reminder comes after 30 days. The rule for adding forgets to ask which company.
create table public.organizations (id bigint generated always as identity (start with 29) primary key, name text not null);
create table public.memberships (organization_id bigint references public.organizations on delete cascade, user_id uuid references auth.users on delete cascade, role text not null check (role in ('owner', 'member')), primary key (organization_id, user_id));
create table public.contacts (id bigint generated always as identity (start with 500) primary key, organization_id bigint not null references public.organizations on delete cascade, name text not null);
create table public.reminders (id bigint generated always as identity (start with 900) primary key, contact_id bigint not null references public.contacts on delete cascade, body text not null, after_days integer not null default 30);
create function public.is_in(org bigint) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.memberships where organization_id = org and user_id = auth.uid()) $$;
alter table public.organizations enable row level security; alter table public.memberships enable row level security; alter table public.contacts enable row level security; alter table public.reminders enable row level security;
create policy a on public.organizations for select to authenticated using (public.is_in(id));
create policy b on public.memberships for select to authenticated using (public.is_in(organization_id));
create policy c on public.contacts for all to authenticated using (public.is_in(organization_id));
create policy d on public.reminders for select to authenticated using (exists (select from public.contacts c where c.id = contact_id and public.is_in(c.organization_id)));
create policy "forgets which" on public.reminders for insert to authenticated with check (exists (select from public.memberships m where m.user_id = auth.uid()));
