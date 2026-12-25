-- Tables made by hand in the dashboard, out of spreadsheets. One name has brackets, one begins with a digit, and one with a space points to another.
create table public."Products (old)" (id bigint generated always as identity primary key, name text);
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users on delete cascade, body text not null);
alter table public."Products (old)" enable row level security; alter table public.notes enable row level security;
create policy b on public.notes for all to authenticated using (user_id = auth.uid());
create table public."2fa_codes" (id bigint generated always as identity primary key, user_id uuid not null references auth.users on delete cascade, code text not null);
alter table public."2fa_codes" enable row level security;
create policy b on public."2fa_codes" for all to authenticated using (user_id = auth.uid());
create table public."Price List" (id uuid primary key default gen_random_uuid(), label text not null);
create table public."Order Items" (id uuid primary key default gen_random_uuid(), price_id uuid not null references public."Price List", user_id uuid not null references auth.users on delete cascade, note text);
create policy a on public."Price List" for select using (true);
create policy b on public."Order Items" for all to authenticated using (user_id = auth.uid());
alter table public."Price List" enable row level security; alter table public."Order Items" enable row level security;
