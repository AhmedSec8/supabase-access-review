-- Bookings: customers book a service, and admins of the app look after everything. There are no companies.
-- Built the way that Lovable and similar tools build most apps: profiles, a table with roles, has_role() and row level security.

create type public.app_role as enum ('admin', 'customer');

create table public.profiles (
    id        uuid primary key references auth.users on delete cascade,
    full_name text not null default '',
    phone     text
);

create table public.user_roles (
    id      uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users on delete cascade,
    role    public.app_role not null,
    unique (user_id, role)
);

create table public.services (
    id          uuid primary key default gen_random_uuid(),
    name        text not null,
    price_cents integer not null check (price_cents >= 0)
);

create table public.bookings (
    id         uuid primary key default gen_random_uuid(),
    user_id    uuid not null default auth.uid() references auth.users on delete cascade,
    service_id uuid not null references public.services on delete cascade,
    starts_at  timestamptz not null default now(),
    note       text not null default '',
    status     text not null default 'requested' check (status in ('requested', 'confirmed', 'cancelled'))
);
create index on public.bookings (user_id);
create index on public.bookings (service_id);

create function public.has_role(_user_id uuid, _role public.app_role) returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select from public.user_roles where user_id = _user_id and role = _role)
$$;

create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    insert into public.profiles (id, full_name) values (new.id, coalesce(new.raw_user_meta_data ->> 'full_name', ''));
    insert into public.user_roles (user_id, role) values (new.id, 'customer');
    return new;
end $$;
create trigger on_auth_user_created after insert on auth.users for each row execute function public.handle_new_user();

alter table public.profiles enable row level security;
alter table public.user_roles enable row level security;
alter table public.services enable row level security;
alter table public.bookings enable row level security;

create policy "own profile" on public.profiles for select to authenticated using (id = (select auth.uid()));
create policy "admins see profiles" on public.profiles for select to authenticated using (public.has_role((select auth.uid()), 'admin'));
create policy "change own profile" on public.profiles for update to authenticated using (id = (select auth.uid()));

create policy "own roles" on public.user_roles for select to authenticated using (user_id = (select auth.uid()));
create policy "admins look after roles" on public.user_roles for all to authenticated using (public.has_role((select auth.uid()), 'admin'));

create policy "everybody sees services" on public.services for select to anon, authenticated using (true);
create policy "admins look after services" on public.services for all to authenticated using (public.has_role((select auth.uid()), 'admin'));

create policy "own bookings" on public.bookings for select to authenticated using (user_id = (select auth.uid()));
create policy "book for oneself" on public.bookings for insert to authenticated with check (user_id = (select auth.uid()));
create policy "change own note" on public.bookings for update to authenticated using (user_id = (select auth.uid()));
create policy "admins look after bookings" on public.bookings for all to authenticated using (public.has_role((select auth.uid()), 'admin'));

revoke all on all tables in schema public from anon, authenticated;
revoke all on all functions in schema public from public, anon, authenticated;
grant execute on function public.has_role to authenticated;
grant select on public.profiles, public.user_roles, public.bookings to authenticated;
grant select on public.services to anon, authenticated;
grant update (full_name, phone) on public.profiles to authenticated;
grant insert (user_id, role), delete on public.user_roles to authenticated;
grant insert, update, delete on public.services to authenticated;
-- Who books does not say whether the booking is confirmed. That is a column of its own, with a function that checks the role.
grant insert (service_id, user_id, starts_at, note), update (note) on public.bookings to authenticated;

create function public.set_booking_status(booking uuid, new_status text) returns void
language plpgsql security definer set search_path = '' as $$
begin
    if not public.has_role(auth.uid(), 'admin') then
        raise exception 'not_allowed' using errcode = 'insufficient_privilege';
    end if;
    update public.bookings set status = new_status where id = booking;
end $$;
revoke all on function public.set_booking_status from public, anon;
grant execute on function public.set_booking_status to authenticated;

insert into storage.buckets (id, name, public) values ('avatars', 'avatars', true);
create policy "own picture" on storage.objects for all to authenticated
    using (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text);
