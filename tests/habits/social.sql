-- A social network: private profiles, followers with requests, likes that are counted, blocked people, notifications made by triggers, answers to comments.
create table public.profiles (id uuid references auth.users on delete cascade not null primary key, updated_at timestamptz, username text unique, full_name text, is_private boolean not null default false, followers_count integer not null default 0, constraint username_length check (char_length(username) >= 3));
create function public.handle_new_user() returns trigger set search_path = '' as $$ begin insert into public.profiles (id, full_name, username) values (new.id, new.raw_user_meta_data->>'full_name', new.raw_user_meta_data->>'username'); return new; end; $$ language plpgsql security definer;
create trigger on_auth_user_created after insert on auth.users for each row execute procedure public.handle_new_user();
create table public.follows (follower_id uuid not null references public.profiles on delete cascade, following_id uuid not null references public.profiles on delete cascade, status text not null default 'accepted' check (status in ('pending', 'accepted')), created_at timestamptz not null default now(), primary key (follower_id, following_id), check (follower_id <> following_id));
create table public.blocks (blocker_id uuid not null references public.profiles on delete cascade, blocked_id uuid not null references public.profiles on delete cascade, primary key (blocker_id, blocked_id), check (blocker_id <> blocked_id));
create table public.posts (id uuid primary key default gen_random_uuid(), author_id uuid not null references public.profiles on delete cascade, body text not null check (char_length(body) <= 280), likes_count integer not null default 0, created_at timestamptz not null default now());
create table public.likes (post_id uuid not null references public.posts on delete cascade, user_id uuid not null references public.profiles on delete cascade, primary key (post_id, user_id));
create table public.comments (id uuid primary key default gen_random_uuid(), post_id uuid not null references public.posts on delete cascade, parent_id uuid references public.comments on delete cascade, author_id uuid not null references public.profiles on delete cascade, body text not null);
create table public.notifications (id bigint generated always as identity primary key, recipient_id uuid not null references public.profiles on delete cascade, actor_id uuid not null references public.profiles on delete cascade, kind text not null check (kind in ('like', 'comment', 'follow')), post_id uuid references public.posts on delete cascade, read boolean not null default false);
create function public.can_see(owner uuid) returns boolean language sql stable security definer set search_path = '' as $$
  select owner = (select auth.uid()) or (not exists (select from public.blocks where blocker_id = owner and blocked_id = (select auth.uid()))
    and (exists (select from public.profiles where id = owner and not is_private) or exists (select from public.follows where following_id = owner and follower_id = (select auth.uid()) and status = 'accepted'))) $$;
create function public.on_like() returns trigger language plpgsql security definer set search_path = '' as $$ declare a uuid; begin
  if tg_op = 'DELETE' then update public.posts set likes_count = likes_count - 1 where id = old.post_id; return old; end if;
  update public.posts set likes_count = likes_count + 1 where id = new.post_id returning author_id into a;
  if a <> new.user_id then insert into public.notifications (recipient_id, actor_id, kind, post_id) values (a, new.user_id, 'like', new.post_id); end if; return new; end $$;
create trigger on_like after insert or delete on public.likes for each row execute function public.on_like();
create function public.on_follow() returns trigger language plpgsql security definer set search_path = '' as $$ begin
  update public.profiles set followers_count = followers_count + 1 where id = new.following_id;
  insert into public.notifications (recipient_id, actor_id, kind) values (new.following_id, new.follower_id, 'follow'); return new; end $$;
create trigger on_follow after insert on public.follows for each row execute function public.on_follow();
alter table public.profiles enable row level security; alter table public.follows enable row level security; alter table public.blocks enable row level security; alter table public.posts enable row level security; alter table public.likes enable row level security; alter table public.comments enable row level security; alter table public.notifications enable row level security;
create policy "Public profiles are viewable by everyone." on public.profiles for select using (true);
create policy "Users can insert their own profile." on public.profiles for insert with check ((select auth.uid()) = id);
create policy "Users can update own profile." on public.profiles for update using ((select auth.uid()) = id);
create policy "see follows" on public.follows for select to authenticated using (true);
create policy "follow" on public.follows for insert to authenticated with check (follower_id = (select auth.uid()));
create policy "accept" on public.follows for update to authenticated using (following_id = (select auth.uid()));
create policy "unfollow" on public.follows for delete to authenticated using ((select auth.uid()) in (follower_id, following_id));
create policy "own blocks" on public.blocks for all to authenticated using (blocker_id = (select auth.uid()));
create policy "read posts" on public.posts for select using (public.can_see(author_id));
create policy "write posts" on public.posts for insert to authenticated with check (author_id = (select auth.uid()));
create policy "change posts" on public.posts for update to authenticated using (author_id = (select auth.uid()));
create policy "remove posts" on public.posts for delete to authenticated using (author_id = (select auth.uid()));
create policy "read likes" on public.likes for select to authenticated using (true);
create policy "like" on public.likes for insert to authenticated with check (user_id = (select auth.uid()) and exists (select from public.posts p where p.id = post_id));
create policy "unlike" on public.likes for delete to authenticated using (user_id = (select auth.uid()));
create policy "read comments" on public.comments for select using (exists (select from public.posts p where p.id = post_id));
create policy "comment" on public.comments for insert to authenticated with check (author_id = (select auth.uid()) and exists (select from public.posts p where p.id = post_id));
create policy "remove comments" on public.comments for delete to authenticated using (author_id = (select auth.uid()) or exists (select from public.posts p where p.id = post_id and p.author_id = (select auth.uid())));
create policy "my notifications" on public.notifications for select to authenticated using (recipient_id = (select auth.uid()));
create policy "mark as read" on public.notifications for update to authenticated using (recipient_id = (select auth.uid()));
