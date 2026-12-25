-- A log without a primary key, written at every sign-up.
create table public.sign_up_log (user_id uuid, what text not null default 'signed up', note text);
insert into public.sign_up_log values ('99999999-9999-4999-8999-999999999999', 'signed up', 'the owner'), ('88888888-8888-4888-8888-888888888888', 'signed up', 'please forget me');
create table public.notes (id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users on delete cascade, body text not null);
create function public.on_signup() returns trigger language plpgsql security definer set search_path = '' as $$ begin insert into public.sign_up_log (user_id) values (new.id); return new; end $$;
create trigger s after insert on auth.users for each row execute function public.on_signup();
alter table public.sign_up_log enable row level security; alter table public.notes enable row level security;
create policy c on public.notes for all to authenticated using (user_id = auth.uid());
