-- As Prisma writes it: names in mixed case, text ids, times without a default, roles in capitals.
create type "Role" as enum ('OWNER', 'ADMIN', 'MEMBER');
create table "Organization" ("id" text primary key default gen_random_uuid()::text, "name" text not null, "slug" text not null unique, "updatedAt" timestamp(3) not null);
create table "Membership" ("id" text primary key default gen_random_uuid()::text, "userId" uuid not null references auth.users on delete cascade, "organizationId" text not null references "Organization" ("id") on delete cascade,
  "role" "Role" not null default 'MEMBER', unique ("userId", "organizationId"));
create table "Project" ("id" text primary key default gen_random_uuid()::text, "organizationId" text not null references "Organization" ("id") on delete cascade, "title" text not null, "createdById" uuid references auth.users, "updatedAt" timestamp(3) not null);
create schema private; grant usage on schema private to authenticated;
create function private.role_in(org text) returns public."Role" language sql stable security definer set search_path = '' as $$ select "role" from public."Membership" where "userId" = auth.uid() and "organizationId" = org $$;
alter table "Organization" enable row level security; alter table "Membership" enable row level security; alter table "Project" enable row level security;
create policy "see" on "Organization" for select to authenticated using (private.role_in("id") is not null);
create policy "edit" on "Organization" for update to authenticated using (private.role_in("id") = 'OWNER');
create policy "see" on "Membership" for select to authenticated using (private.role_in("organizationId") is not null);
create policy "manage" on "Membership" for all to authenticated using (private.role_in("organizationId") = 'OWNER');
create policy "see" on "Project" for select to authenticated using (private.role_in("organizationId") is not null);
create policy "manage" on "Project" for all to authenticated using (private.role_in("organizationId") in ('OWNER', 'ADMIN'));
