-- An AI chat with subscriptions, after the well-known Stripe example. Prices and subscriptions come from a webhook, people only read them.
create extension if not exists vector with schema extensions;
create type public.pricing_type as enum ('one_time', 'recurring');
create type public.subscription_status as enum ('trialing', 'active', 'canceled', 'incomplete', 'past_due', 'unpaid');
create table public.users (id uuid references auth.users not null primary key, full_name text, avatar_url text, billing_address jsonb, payment_method jsonb);
create table public.customers (id uuid references auth.users not null primary key, stripe_customer_id text);
create table public.products (id text primary key, active boolean, name text, description text, image text, metadata jsonb);
create table public.prices (id text primary key, product_id text references public.products, active boolean, unit_amount bigint, currency text check (char_length(currency) = 3), type public.pricing_type, metadata jsonb);
create table public.subscriptions (
  id text primary key, user_id uuid references auth.users not null, status public.subscription_status, metadata jsonb, price_id text references public.prices, quantity integer,
  cancel_at_period_end boolean, created timestamptz not null default timezone('utc'::text, now()), current_period_end timestamptz not null default timezone('utc'::text, now())
);
create table public.chats (id uuid primary key default gen_random_uuid(), user_id uuid not null default auth.uid() references public.users on delete cascade, title text not null default 'New chat', visibility text not null default 'private' check (visibility in ('private', 'public')), created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table public.messages (id bigint generated always as identity primary key, chat_id uuid not null references public.chats on delete cascade, role text not null check (role in ('user', 'assistant', 'system')), parts jsonb not null, created_at timestamptz not null default now());
create table public.documents (id bigserial primary key, user_id uuid not null default auth.uid() references public.users on delete cascade, content text not null, metadata jsonb, embedding extensions.vector(384));
create index on public.documents using hnsw (embedding extensions.vector_cosine_ops);
create table public.usage (user_id uuid not null references public.users on delete cascade, day date not null default current_date, messages integer not null default 0, primary key (user_id, day));
create function public.handle_new_user() returns trigger as $$ begin insert into public.users (id, full_name, avatar_url) values (new.id, new.raw_user_meta_data->>'full_name', new.raw_user_meta_data->>'avatar_url'); return new; end; $$ language plpgsql security definer;
create trigger on_auth_user_created after insert on auth.users for each row execute procedure public.handle_new_user();
create function public.touch() returns trigger language plpgsql as $$ begin new.updated_at = now(); return new; end $$;
create trigger touch before update on public.chats for each row execute function public.touch();
create function public.count_message() returns trigger language plpgsql security definer set search_path = '' as $$ declare u uuid; begin
  select user_id into u from public.chats where id = new.chat_id;
  insert into public.usage (user_id, messages) values (u, 1) on conflict (user_id, day) do update set messages = public.usage.messages + 1;
  if (select messages from public.usage where user_id = u and day = current_date) > 50 then raise exception 'daily limit reached'; end if; return new; end $$;
create trigger count_message after insert on public.messages for each row execute function public.count_message();
create function public.match_documents(query_embedding extensions.vector(384), match_count int default 5) returns table (id bigint, content text, similarity float) language sql stable set search_path = '' as $$
  select d.id, d.content, 1 - (d.embedding operator(extensions.<=>) query_embedding) from public.documents d order by d.embedding operator(extensions.<=>) query_embedding limit match_count $$;
insert into public.products (id, active, name) values ('prod_1', true, 'Hobby'), ('prod_2', true, 'Pro'); insert into public.prices (id, product_id, active, unit_amount, currency, type) values ('price_1', 'prod_1', true, 900, 'usd', 'recurring');
alter table public.users enable row level security; alter table public.customers enable row level security; alter table public.products enable row level security; alter table public.prices enable row level security; alter table public.subscriptions enable row level security;
alter table public.chats enable row level security; alter table public.messages enable row level security; alter table public.documents enable row level security; alter table public.usage enable row level security;
create policy "Can view own user data." on public.users for select using (auth.uid() = id);
create policy "Can update own user data." on public.users for update using (auth.uid() = id);
create policy "Allow public read-only access." on public.products for select using (true);
create policy "Allow public read-only access." on public.prices for select using (true);
create policy "Can only view own subs data." on public.subscriptions for select using (auth.uid() = user_id);
create policy "own chats" on public.chats for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
create policy "shared chats" on public.chats for select using (visibility = 'public');
create policy "read messages" on public.messages for select using (exists (select from public.chats c where c.id = chat_id));
create policy "write messages" on public.messages for insert to authenticated with check (role = 'user' and exists (select from public.chats c where c.id = chat_id and c.user_id = auth.uid()));
create policy "own documents" on public.documents for all to authenticated using (auth.uid() = user_id);
create policy "own usage" on public.usage for select to authenticated using (auth.uid() = user_id);
