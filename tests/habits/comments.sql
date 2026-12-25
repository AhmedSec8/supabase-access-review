-- Tickets of a company, comments by a person. The company of a person stands in the profile. The rule for comments forgets to ask whose ticket it is.
create table public.companies (id uuid primary key default gen_random_uuid(), name text not null);
create table public.profiles (id uuid primary key references auth.users on delete cascade, company_id uuid references public.companies on delete cascade, role text not null default 'member' check (role in ('admin', 'member')), full_name text);
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin insert into public.profiles (id, full_name) values (new.id, new.raw_user_meta_data ->> 'full_name'); return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
create table public.tickets (id uuid primary key default gen_random_uuid(), company_id uuid not null references public.companies on delete cascade, title text not null);
create table public.comments (id uuid primary key default gen_random_uuid(), author_id uuid not null default auth.uid() references public.profiles on delete cascade, ticket_id uuid not null references public.tickets on delete cascade, body text not null);
create function public.my_company() returns uuid language sql stable security definer set search_path = '' as $$ select company_id from public.profiles where id = auth.uid() $$;
alter table public.companies enable row level security; alter table public.profiles enable row level security; alter table public.tickets enable row level security; alter table public.comments enable row level security;
create policy a on public.companies for select to authenticated using (id = public.my_company());
create policy b on public.profiles for select to authenticated using (company_id = public.my_company() or id = auth.uid());
create policy c on public.tickets for all to authenticated using (company_id = public.my_company());
create policy d on public.comments for select to authenticated using (exists (select from public.tickets t where t.id = ticket_id and t.company_id = public.my_company()));
create policy "forgets whose ticket" on public.comments for insert to authenticated with check (author_id = auth.uid() and public.my_company() is not null);
