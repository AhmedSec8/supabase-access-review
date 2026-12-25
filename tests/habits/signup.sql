-- Everybody who signs up gets a workspace of their own, made by a trigger.
create table public.workspaces (id uuid primary key default gen_random_uuid(), name text not null, owner_id uuid not null references auth.users on delete cascade, plan text not null default 'free' check (plan in ('free','pro')), created_at timestamptz default now());
create table public.workspace_members (workspace_id uuid references public.workspaces on delete cascade, user_id uuid references auth.users on delete cascade, role text not null default 'member', primary key (workspace_id, user_id));
create table public.boards (id bigint generated always as identity primary key, workspace_id uuid not null references public.workspaces on delete cascade, title varchar(40) not null check (length(title) between 3 and 40), color char(7) not null check (color ~ '^#[0-9a-f]{6}$'));
create table public.cards (id bigserial primary key, board_id bigint not null references public.boards, body text not null, due date, position double precision not null, assignee_id uuid references auth.users);
create or replace function public.is_member(w uuid) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.workspace_members m where m.workspace_id = w and m.user_id = (select auth.uid())) $$;
create or replace function public.is_owner(w uuid) returns boolean language sql stable security definer set search_path = '' as $$ select exists (select from public.workspace_members m where m.workspace_id = w and m.user_id = (select auth.uid()) and m.role = 'owner') $$;
create function public.handle_new_user() returns trigger language plpgsql security definer set search_path = '' as $$
declare w uuid; begin
  insert into public.workspaces (name, owner_id) values (coalesce(new.raw_user_meta_data->>'company_name', 'My workspace'), new.id) returning id into w;
  insert into public.workspace_members values (w, new.id, 'owner'); return new; end $$;
create trigger on_auth_user_created after insert on auth.users for each row execute function public.handle_new_user();
alter table public.workspaces enable row level security; alter table public.workspace_members enable row level security; alter table public.boards enable row level security; alter table public.cards enable row level security;
create policy a on public.workspaces for select to authenticated using (public.is_member(id));
create policy b on public.workspaces for update to authenticated using (public.is_owner(id));
create policy c on public.workspace_members for select to authenticated using (public.is_member(workspace_id));
create policy d on public.workspace_members for all to authenticated using (public.is_owner(workspace_id)) with check (public.is_owner(workspace_id));
create policy e on public.boards for all to authenticated using (public.is_member(workspace_id));
create policy f on public.cards for all to authenticated using (exists (select from public.boards b where b.id = board_id and public.is_member(b.workspace_id)));
