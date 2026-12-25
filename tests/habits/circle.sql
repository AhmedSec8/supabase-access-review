-- Teams point to their owner, and people point to their team. Whatever is done is written down by a trigger, with no key to anything.
create table public.teams (id uuid primary key default gen_random_uuid(), title text not null, owner_id uuid not null);
create table public.people (id uuid primary key references auth.users on delete cascade, nickname text not null, team_id uuid references public.teams on delete set null, role text not null default 'player');
alter table public.teams add foreign key (owner_id) references public.people on delete cascade;
create table public.matches (id bigint generated always as identity primary key, team_id uuid not null references public.teams on delete cascade, place text not null, starts_at timestamptz not null, ends_at timestamptz not null, check (ends_at > starts_at));
create table public.goals (id bigint generated always as identity primary key, match_id bigint not null references public.matches on delete cascade, scorer_id uuid references public.people on delete set null, minute integer not null check (minute between 1 and 120), answer_to bigint references public.goals on delete cascade);
create function public.new_person() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  insert into public.people (id, nickname) values (new.id, new.raw_user_meta_data ->> 'username'); return new; end $$;
create trigger new_person after insert on auth.users for each row execute function public.new_person();
create function public.my_team() returns uuid language sql stable security definer set search_path = '' as $$ select team_id from public.people where id = auth.uid() $$;
create function public.my_role() returns text language sql stable security definer set search_path = '' as $$ select role from public.people where id = auth.uid() $$;
alter table public.teams enable row level security; alter table public.people enable row level security; alter table public.matches enable row level security; alter table public.goals enable row level security;
create policy a on public.teams for select to authenticated using (id = public.my_team());
create policy b on public.people for select to authenticated using (team_id = public.my_team() or id = auth.uid());
create policy c on public.matches for select to authenticated using (team_id = public.my_team());
create policy d on public.matches for all to authenticated using (team_id = public.my_team() and public.my_role() = 'coach');
create policy e on public.goals for select to authenticated using (exists (select from public.matches m where m.id = match_id and m.team_id = public.my_team()));
create policy f on public.goals for insert to authenticated with check (public.my_role() in ('coach', 'captain') and exists (select from public.matches m where m.id = match_id and m.team_id = public.my_team()));
