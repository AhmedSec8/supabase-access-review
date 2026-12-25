-- Every new account takes the next free invite code. By habit the key to the account says "on delete cascade".
create table public.profiles (id uuid primary key references auth.users on delete cascade, full_name text, created_at timestamptz default now());
create table public.invite_codes (code text primary key, note text, used_by uuid references auth.users on delete cascade);
insert into public.invite_codes (code, note) select 'CODE-' || n, 'printed on card ' || n from generate_series(1, 20) n;
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.profiles (id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name');
  update public.invite_codes set used_by = new.id where code = (select code from public.invite_codes where used_by is null order by code limit 1);
  return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references public.profiles on delete cascade, body text not null);
alter table public.profiles enable row level security; alter table public.invite_codes enable row level security; alter table public.notes enable row level security;
create policy a on public.profiles for select to authenticated using (id = auth.uid());
create policy b on public.invite_codes for select to authenticated using (used_by = auth.uid());
create policy c on public.notes for all to authenticated using (user_id = auth.uid());
