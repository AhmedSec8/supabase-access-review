-- A shop. Guests can order without an account. Staff are in user_roles. The key of a product is its SKU.
create type public.app_role as enum ('admin', 'support');
create table public.user_roles (user_id uuid not null references auth.users on delete cascade, role public.app_role not null, primary key (user_id, role));
create table public.user_addresses (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  kind text not null default 'shipping' check (kind in ('billing', 'shipping')),
  street text not null, city text not null, zip text not null
);
create table public.products (
  sku text primary key check (sku ~ '^[A-Za-z0-9-]{2,40}$'),
  name text not null, price_cents integer not null check (price_cents > 0), stock integer not null default 10 check (stock >= 0), active boolean not null default true
);
insert into public.products values ('MUG-01', 'Mug', 900, 100, true), ('TEE-01', 'T-shirt', 1900, 100, true);
create table public.orders (
  id bigint generated always as identity primary key,
  user_id uuid references auth.users on delete set null default auth.uid(),
  guest_email text,
  status text not null default 'pending' check (status in ('pending', 'paid', 'shipped', 'cancelled')),
  total_cents integer not null default 0,
  created_at timestamptz not null default now(),
  constraint somebody check (user_id is not null or guest_email is not null)
);
create table public.order_lines (
  order_id bigint not null references public.orders on delete cascade,
  line_no smallint not null,
  sku text not null references public.products,
  quantity integer not null check (quantity between 1 and 20),
  primary key (order_id, line_no)
);
create function public.has_role(r public.app_role) returns boolean language sql stable security definer set search_path = '' as
  $$ select exists (select from public.user_roles where user_id = auth.uid() and role = r) $$;
create function public.take_from_stock() returns trigger language plpgsql security definer set search_path = '' as $$
begin update public.products set stock = stock - new.quantity where sku = new.sku; return new; end $$;
create trigger take_from_stock after insert on public.order_lines for each row execute function public.take_from_stock();
alter table public.user_roles enable row level security;
alter table public.user_addresses enable row level security;
alter table public.products enable row level security;
alter table public.orders enable row level security;
alter table public.order_lines enable row level security;
create policy "own roles" on public.user_roles for select to authenticated using (user_id = (select auth.uid()));
create policy "admins give roles" on public.user_roles for all to authenticated using (public.has_role('admin')) with check (public.has_role('admin'));
create policy "own addresses" on public.user_addresses for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy "support sees addresses" on public.user_addresses for select to authenticated using (public.has_role('support') or public.has_role('admin'));
create policy "shop window" on public.products for select using (active);
create policy "admins manage products" on public.products for all to authenticated using (public.has_role('admin')) with check (public.has_role('admin'));
create policy "people order" on public.orders for insert to authenticated with check (user_id = (select auth.uid()) and status = 'pending');
create policy "guests order" on public.orders for insert to anon with check (user_id is null and guest_email is not null and status = 'pending');
create policy "own orders" on public.orders for select to authenticated using (user_id = (select auth.uid()));
create policy "staff see orders" on public.orders for select to authenticated using (public.has_role('support') or public.has_role('admin'));
create policy "staff change orders" on public.orders for update to authenticated using (public.has_role('support') or public.has_role('admin'));
create policy "own lines" on public.order_lines for select to authenticated using (exists (select from public.orders o where o.id = order_id and o.user_id = (select auth.uid())));
create policy "add lines" on public.order_lines for insert to authenticated with check (exists (select from public.orders o where o.id = order_id and o.user_id = (select auth.uid()) and o.status = 'pending'));
create policy "staff see lines" on public.order_lines for select to authenticated using (public.has_role('support') or public.has_role('admin'));
