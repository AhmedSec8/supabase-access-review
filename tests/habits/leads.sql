-- Whoever joins sales gets the leads that nobody has. If the person goes, the lead is free again (on delete set null).
create table public.profiles (id uuid primary key default gen_random_uuid(), user_id uuid not null unique references auth.users on delete cascade, full_name text);
create table public.leads (id bigint generated always as identity primary key, company text not null, assignee_id uuid references public.profiles on delete set null);
insert into public.leads (company) select 'Customer ' || n from generate_series(1, 5) n;
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.profiles (user_id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name');
  update public.leads set assignee_id = (select id from public.profiles where user_id = new.id) where assignee_id is null; return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
alter table public.profiles enable row level security; alter table public.leads enable row level security;
create policy a on public.profiles for select to authenticated using (user_id = auth.uid());
create policy b on public.leads for select to authenticated using (assignee_id in (select id from public.profiles));
