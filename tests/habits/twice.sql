-- Codes that are unique but have no primary key, and two rows that are the same, in which every sign-up is counted.
create table public.profiles (id uuid primary key references auth.users on delete cascade, full_name text);
create table public.invite_codes (code text unique, note text, used_by uuid references auth.users on delete cascade);
insert into public.invite_codes (code, note) select 'CODE-' || n, 'printed on card ' || n from generate_series(1, 20) n;
create table public.site_stats (sign_ups integer not null default 0); insert into public.site_stats values (41); insert into public.site_stats values (41);
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.profiles (id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name');
  update public.site_stats set sign_ups = sign_ups + 1;
  update public.invite_codes set used_by = new.id where code = (select code from public.invite_codes where used_by is null order by code limit 1);
  return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references public.profiles on delete cascade, body text not null);
alter table public.profiles enable row level security; alter table public.invite_codes enable row level security; alter table public.site_stats enable row level security; alter table public.notes enable row level security;
create policy a on public.profiles for select to authenticated using (id = auth.uid());
create policy c on public.notes for all to authenticated using (user_id = auth.uid());
