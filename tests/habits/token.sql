-- The role and the company stand in the token. Sign-in by e-mail is off.
create table public.articles (id uuid primary key default gen_random_uuid(), title text not null, body text, published boolean not null default false, author_id uuid default auth.uid());
create table public.comments (id uuid primary key default gen_random_uuid(), article_id uuid not null references public.articles on delete cascade, user_id uuid not null default auth.uid(), text text not null);
alter table public.articles enable row level security; alter table public.comments enable row level security;
create policy "published ones are for all" on public.articles for select using (published or (auth.jwt() -> 'app_metadata' ->> 'role') in ('admin', 'editor'));
create policy "editors write" on public.articles for insert to authenticated with check ((auth.jwt() -> 'app_metadata' ->> 'role') in ('admin', 'editor'));
create policy "editors change" on public.articles for update to authenticated using ((select auth.jwt() -> 'app_metadata' ->> 'role') = any (array['admin', 'editor']));
create policy "admins remove" on public.articles for delete to authenticated using ((auth.jwt() -> 'app_metadata' ->> 'role') = 'admin');
create policy "comments are read" on public.comments for select to authenticated using (true);
create policy "own comments" on public.comments for insert to authenticated with check (user_id = auth.uid());
create policy "own comments go" on public.comments for delete to authenticated using (user_id = auth.uid() or (auth.jwt() -> 'app_metadata' ->> 'role') = 'admin');
