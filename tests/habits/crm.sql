-- A CRM with numbers as keys. Triggers fill in who and which company, and refuse whoever is not signed in. People come in by an invitation to their e-mail.
create table public.organizations (id bigint generated always as identity primary key, name text not null, plan text not null default 'free' check (plan in ('free', 'pro')));
create table public.memberships (
  id bigint generated always as identity primary key, organization_id bigint not null references public.organizations on delete cascade,
  user_id uuid not null references auth.users on delete cascade, role text not null default 'member' check (role in ('owner', 'admin', 'member')), unique (organization_id, user_id)
);
create table public.invitations (
  id bigint generated always as identity primary key, organization_id bigint not null references public.organizations on delete cascade,
  email text not null, role text not null default 'member' check (role in ('admin', 'member')), token uuid not null default gen_random_uuid() unique, accepted_at timestamptz
);
create table public.contacts (
  id bigint generated always as identity primary key, organization_id bigint not null references public.organizations on delete cascade,
  created_by uuid not null references auth.users, name text not null, email text, score integer not null default 0
);
create table public.activities (
  id bigint generated always as identity primary key, user_id uuid references auth.users on delete cascade, action text not null, contact_id bigint references public.contacts on delete set null,
  created_at timestamptz not null default now()
);
create function public.my_org() returns bigint language sql stable security definer set search_path = '' as
  $$ select organization_id from public.memberships where user_id = auth.uid() order by id limit 1 $$;
create function public.is_in(org bigint) returns boolean language sql stable security definer set search_path = '' as
  $$ select exists (select from public.memberships where organization_id = org and user_id = auth.uid()) $$;
create function public.leads(org bigint) returns boolean language sql stable security definer set search_path = '' as
  $$ select exists (select from public.memberships where organization_id = org and user_id = auth.uid() and role in ('owner', 'admin')) $$;
create function public.fill_in() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  new.created_by := auth.uid(); new.organization_id := public.my_org(); return new;
end $$;
create trigger fill_in before insert on public.contacts for each row execute function public.fill_in();
create function public.log_contact() returns trigger language plpgsql security definer set search_path = '' as $$
begin insert into public.activities (user_id, action, contact_id) values (auth.uid(), lower(tg_op), new.id); return new; end $$;
create trigger log_contact after insert or update on public.contacts for each row execute function public.log_contact();
create function public.accept_invitation(t uuid) returns bigint language plpgsql security definer set search_path = '' as $$
declare i public.invitations; begin
  select * into i from public.invitations where token = t and accepted_at is null and email = (auth.jwt() ->> 'email');
  if not found then raise exception 'no such invitation'; end if;
  insert into public.memberships (organization_id, user_id, role) values (i.organization_id, auth.uid(), i.role);
  update public.invitations set accepted_at = now() where id = i.id; return i.organization_id;
end $$;
revoke execute on function public.accept_invitation from anon, public;
alter table public.organizations enable row level security;
alter table public.memberships enable row level security;
alter table public.invitations enable row level security;
alter table public.contacts enable row level security;
alter table public.activities enable row level security;
create policy a on public.organizations for select to authenticated using (public.is_in(id));
create policy b on public.organizations for update to authenticated using (public.leads(id));
create policy c on public.memberships for select to authenticated using (public.is_in(organization_id));
create policy d on public.memberships for delete to authenticated using (public.leads(organization_id));
create policy e on public.invitations for all to authenticated using (public.leads(organization_id));
create policy f on public.invitations for select to authenticated using (email = (select auth.jwt() ->> 'email'));
create policy g on public.contacts for select to authenticated using (public.is_in(organization_id));
create policy h on public.contacts for insert to authenticated with check (true); -- the trigger sees to it
create policy i on public.contacts for update to authenticated using (public.is_in(organization_id));
create policy j on public.contacts for delete to authenticated using (public.leads(organization_id));
create policy k on public.activities for select to authenticated using (user_id = auth.uid());
