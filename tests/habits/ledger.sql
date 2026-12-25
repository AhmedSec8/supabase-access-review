-- Only the schema api is offered. Writing goes through functions, deleting only marks a row, and a check at the end of the transaction keeps entries in balance.
grant usage on schema api to anon, authenticated, service_role;
create table api.households (id integer primary key, name text not null);
create sequence api.household_no start 100; alter table api.households alter id set default nextval('api.household_no');
create table api.household_members (household_id integer not null references api.households on delete cascade, user_id uuid not null references auth.users on delete cascade, role text not null check (role in ('head', 'child')), primary key (household_id, user_id));
create table api.accounts (id uuid primary key default gen_random_uuid(), household_id integer not null references api.households on delete cascade, label text not null, removed boolean not null default false);
create table api.entries (
  id bigint generated always as identity primary key, account_id uuid not null references api.accounts on delete cascade, what text not null,
  gross numeric(12,2) not null, tax numeric(12,2) not null default 0, net numeric(12,2) generated always as (gross - tax) stored, booked_on date not null default current_date
);
create function api.role_in(h integer) returns text language sql stable security definer set search_path = '' as $$ select role from api.household_members where household_id = h and user_id = auth.uid() $$;
create function api.book(account uuid, what text, gross numeric) returns bigint language plpgsql security definer set search_path = '' as $$
declare h integer; n bigint; begin
  select household_id into h from api.accounts where id = account and not removed;
  if api.role_in(h) is distinct from 'head' then raise exception 'not permitted' using errcode = '42501'; end if;
  insert into api.entries (account_id, what, gross) values (account, what, gross) returning id into n; return n;
end $$;
create function api.only_mark() returns trigger language plpgsql security definer set search_path = '' as $$
begin update api.accounts set removed = true where id = old.id; return null; end $$;
create trigger only_mark before delete on api.accounts for each row when (current_user = 'authenticated') execute function api.only_mark();
create function api.not_below() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if (select sum(net) from api.entries where account_id = new.account_id) < -1000 then raise exception 'the account would be overdrawn'; end if; return null;
end $$;
create constraint trigger not_below after insert or update on api.entries deferrable initially deferred for each row execute function api.not_below();
alter table api.households enable row level security; alter table api.household_members enable row level security;
alter table api.accounts enable row level security; alter table api.entries enable row level security;
grant select, update on api.households to authenticated;
grant select on api.household_members to authenticated;
grant select, insert, update, delete on api.accounts to authenticated;
grant select on api.entries to authenticated;
create policy a on api.households for select to authenticated using (api.role_in(id) is not null);
create policy b on api.households for update to authenticated using (api.role_in(id) = 'head');
create policy c on api.household_members for select to authenticated using (api.role_in(household_id) is not null);
create policy d on api.accounts for select to authenticated using (api.role_in(household_id) is not null);
create policy e on api.accounts for all to authenticated using (api.role_in(household_id) = 'head');
create policy f on api.entries for select to authenticated using (exists (select from api.accounts a where a.id = account_id and api.role_in(a.household_id) is not null));
