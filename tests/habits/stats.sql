-- A trigger counts sign-ups in a table with a primary key.
create table public.profiles (id uuid primary key references auth.users on delete cascade, full_name text);
create table public.site_stats (id integer primary key default 1, sign_ups integer not null default 0); insert into public.site_stats values (1, 41);
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.profiles (id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name'); update public.site_stats set sign_ups = sign_ups + 1; return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references public.profiles on delete cascade, body text not null);
alter table public.profiles enable row level security; alter table public.site_stats enable row level security; alter table public.notes enable row level security;
create policy a on public.profiles for select to authenticated using (id = auth.uid());
create policy c on public.notes for all to authenticated using (user_id = auth.uid());
