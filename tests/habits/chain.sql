-- Orders come only from the shop, never from a person, so the draft cannot add an example. What hangs on an order, and what hangs on that, has to be left out with it.
create table public.orders (id bigint generated always as identity primary key, user_id uuid not null references auth.users on delete cascade, reference text not null);
create table public.order_lines (id bigint generated always as identity primary key, order_id bigint not null references public.orders on delete cascade, user_id uuid not null references auth.users on delete cascade, item text not null);
create table public.line_notes (id bigint generated always as identity primary key, line_id bigint not null references public.order_lines on delete cascade, user_id uuid not null references auth.users on delete cascade, body text not null);
create table public.wishes (id bigint generated always as identity primary key, user_id uuid not null references auth.users on delete cascade, item text not null);
create function public.from_the_shop() returns trigger language plpgsql as $$ begin
  if auth.uid() is not null then raise exception 'orders come from the shop'; end if; return new; end $$;
create trigger from_the_shop before insert on public.orders for each row execute function public.from_the_shop();
alter table public.orders enable row level security; alter table public.order_lines enable row level security;
alter table public.line_notes enable row level security; alter table public.wishes enable row level security;
create policy a on public.orders for select to authenticated using (user_id = (select auth.uid()));
create policy b on public.order_lines for select to authenticated using (user_id = (select auth.uid()));
create policy c on public.line_notes for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy d on public.wishes for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
