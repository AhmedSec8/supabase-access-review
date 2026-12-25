-- The company stands in the token only. There is no table that says who belongs to it.
create table public.tenants (id uuid primary key default gen_random_uuid(), name text not null);
create table public.documents (id uuid primary key default gen_random_uuid(), tenant_id uuid not null, title text not null, uploaded_by uuid default auth.uid());
alter table public.tenants enable row level security; alter table public.documents enable row level security;
create policy a on public.tenants for select to authenticated using (id = (auth.jwt() -> 'app_metadata' ->> 'tenant_id')::uuid);
create policy b on public.documents for all to authenticated using (tenant_id = (auth.jwt() -> 'app_metadata' ->> 'tenant_id')::uuid);
