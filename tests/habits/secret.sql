-- Roles in a schema that the API does not offer, with a name that has a space, and no list of them anywhere but in the rules.
create schema private; grant usage on schema private to authenticated;
create table private.user_roles (user_id uuid primary key references auth.users on delete cascade, role text not null default 'Reader');
create function private.my_role() returns text language sql stable security definer set search_path = '' as $$ select role from private.user_roles where user_id = auth.uid() $$;
create table public.pages (id smallint generated always as identity primary key, slug text not null unique check (slug = lower(slug)), title text not null default '', views integer not null default 0, meta jsonb);
create table public.revisions (page_id smallint not null references public.pages on delete restrict, number integer not null, author uuid not null, body text not null, primary key (page_id, number));
alter table public.pages enable row level security; alter table public.revisions enable row level security;
create policy "all read" on public.pages for select using (true);
create policy "super admins write" on public.pages for all to authenticated using ((select private.my_role()) = 'Super Admin') with check ((select private.my_role()) = 'Super Admin');
create policy "writers add" on public.revisions for insert to authenticated with check (private.my_role() in ('Super Admin', 'Writer') and author = auth.uid());
create policy "staff read" on public.revisions for select to authenticated using (private.my_role() <> 'Reader');
create view public.latest as select p.slug, r.body from public.pages p join public.revisions r on r.page_id = p.id;
