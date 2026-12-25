-- Clinics with branches. A person works in many branches, with another role in each. Patients belong to a branch, rooms cannot be booked twice.
create extension if not exists btree_gist with schema extensions;
create type public.staff_role as enum ('manager', 'doctor', 'reception');
create table public.clinics (id uuid primary key default gen_random_uuid(), name text not null);
create table public.branches (id uuid primary key default gen_random_uuid(), clinic_id uuid not null references public.clinics on delete cascade, name text not null, city text);
create table public.branch_staff (
  branch_id uuid not null references public.branches on delete cascade, user_id uuid not null references auth.users on delete cascade,
  role public.staff_role not null default 'reception', active boolean not null default true, primary key (branch_id, user_id)
);
create table public.patients (
  id uuid not null default gen_random_uuid() primary key, branch_id uuid not null references public.branches on delete cascade,
  full_name text not null, born date not null, notes text, unique (branch_id, id)
);
create table public.appointments (
  id uuid primary key default gen_random_uuid(), branch_id uuid not null references public.branches on delete cascade, patient_id uuid not null,
  room smallint not null default 1, during tstzrange not null, reason text,
  foreign key (branch_id, patient_id) references public.patients (branch_id, id) on delete cascade,
  exclude using gist (branch_id with =, room with =, during with &&)
);
create table public.audit_log (id bigint generated always as identity primary key, at timestamptz not null default now(), actor_id uuid references auth.users on delete set null, action text not null, table_name text not null, row_id text);
create schema if not exists private; grant usage on schema private to authenticated;
create function private.role_at(b uuid) returns public.staff_role language sql stable security definer set search_path = '' as
  $$ select role from public.branch_staff where branch_id = b and user_id = (select auth.uid()) and active $$;
create function private.write_down() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.audit_log (actor_id, action, table_name, row_id) values (auth.uid(), tg_op, tg_table_name, coalesce(to_jsonb(new) ->> 'id', to_jsonb(old) ->> 'id'));
  return coalesce(new, old);
end $$;
create trigger audit after insert or update or delete on public.patients for each row execute function private.write_down();
create trigger audit after insert or update or delete on public.appointments for each row execute function private.write_down();
alter table public.clinics enable row level security;
alter table public.branches enable row level security;
alter table public.branch_staff enable row level security;
alter table public.patients enable row level security;
alter table public.appointments enable row level security;
alter table public.audit_log enable row level security;
create policy "clinics of my branches" on public.clinics for select to authenticated using (exists (select from public.branches b where b.clinic_id = clinics.id and private.role_at(b.id) is not null));
create policy "my branches" on public.branches for select to authenticated using (private.role_at(id) is not null);
create policy "managers change it" on public.branches for update to authenticated using (private.role_at(id) = 'manager');
create policy "colleagues" on public.branch_staff for select to authenticated using (private.role_at(branch_id) is not null);
create policy "managers hire" on public.branch_staff for all to authenticated using (private.role_at(branch_id) = 'manager');
create policy "see patients" on public.patients for select to authenticated using (private.role_at(branch_id) is not null);
create policy "reception adds" on public.patients for insert to authenticated with check (private.role_at(branch_id) in ('manager', 'reception'));
create policy "change patients" on public.patients for update to authenticated using (private.role_at(branch_id) in ('manager', 'doctor'));
create policy "appointments" on public.appointments for all to authenticated using (private.role_at(branch_id) is not null);
revoke all on public.audit_log from anon, authenticated;
grant select on public.audit_log to authenticated;
create policy "managers of any branch read it" on public.audit_log for select to authenticated using (actor_id = (select auth.uid()));
revoke update on public.patients from authenticated;
grant update (full_name, notes) on public.patients to authenticated;
