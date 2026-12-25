-- A marketplace. Everybody buys and sells, there are no roles. Rows point to profiles(user_id), listings are never really deleted.
create table public.profiles (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references auth.users on delete cascade,
  display_name text not null default 'Somebody', bio text, is_verified boolean not null default false, updated_at timestamptz not null default now()
);
create function public.handle_new_user() returns trigger language plpgsql security definer set search_path = '' as $$
begin insert into public.profiles (user_id, display_name) values (new.id, coalesce(new.raw_user_meta_data ->> 'full_name', 'Somebody')); return new; end $$;
create trigger on_auth_user_created after insert on auth.users for each row execute function public.handle_new_user();
-- Nobody verifies themselves: the old value simply stays.
create function public.keep_verified() returns trigger language plpgsql as $$
begin
  if current_user in ('anon', 'authenticated') then new.is_verified := old.is_verified; end if;
  new.updated_at := now(); return new;
end $$;
create trigger keep_verified before update on public.profiles for each row execute function public.keep_verified();
create table public.listings (
  id uuid primary key default gen_random_uuid(),
  seller_id uuid not null references public.profiles (user_id) on delete cascade,
  title text not null, price numeric(10,2) not null check (price >= 0), deleted_at timestamptz, created_at timestamptz not null default now()
);
create table public.offers (
  id uuid primary key default gen_random_uuid(),
  listing_id uuid not null references public.listings on delete cascade,
  buyer_id uuid not null references public.profiles (user_id) on delete cascade,
  seller_id uuid not null references public.profiles (user_id) on delete cascade,
  amount numeric(10,2) not null check (amount > 0), message text, accepted boolean not null default false,
  constraint not_to_oneself check (buyer_id <> seller_id)
);
create table public.favourites (
  user_id uuid not null references public.profiles (user_id) on delete cascade, listing_id uuid not null references public.listings on delete cascade,
  note text, primary key (user_id, listing_id)
);
alter table public.profiles enable row level security;
alter table public.listings enable row level security;
alter table public.offers enable row level security;
alter table public.favourites enable row level security;
create policy "profiles are public" on public.profiles for select using (true);
create policy "own profile" on public.profiles for update to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "not the deleted ones" on public.listings as restrictive for select using (deleted_at is null);
create policy "listings are public" on public.listings for select using (true);
create policy "sell" on public.listings for insert to authenticated with check (seller_id = auth.uid());
create policy "change own listing" on public.listings for update to authenticated using (seller_id = auth.uid()) with check (seller_id = auth.uid());
create policy "both see the offer" on public.offers for select to authenticated using (auth.uid() in (buyer_id, seller_id));
create policy "make an offer" on public.offers for insert to authenticated with check (buyer_id = auth.uid() and exists (select from public.listings l where l.id = listing_id and l.seller_id = offers.seller_id));
create policy "take back" on public.offers for delete to authenticated using (buyer_id = auth.uid() and not accepted);
create policy "own favourites" on public.favourites for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
