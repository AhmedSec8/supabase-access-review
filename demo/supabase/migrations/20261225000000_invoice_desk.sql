-- The invoice desk: two or more companies share one database, and people may let an assistant work for them.
--
-- Who may do what is decided here and nowhere else. The page, the assistant and anybody with a token of a person
-- come through the same rules. The table of permissions in words is in demo/access.yaml.

create schema private;
revoke all on schema private from public;

create table public.companies (
    id   uuid primary key default gen_random_uuid(),
    name text not null check (length(name) between 1 and 80)
);

create table public.members (
    company_id uuid not null references public.companies on delete cascade,
    person_id  uuid not null references auth.users on delete cascade,
    name       text not null check (length(name) between 1 and 80),
    role       text not null check (role in ('manager', 'staff')),
    primary key (company_id, person_id)
);
create index on public.members (person_id);

create table public.invoices (
    id             uuid primary key default gen_random_uuid(),
    company_id     uuid not null references public.companies on delete cascade,
    number         integer not null check (number > 0),
    customer       text not null check (length(customer) between 1 and 120),
    note           text not null default '' check (length(note) <= 1000),
    amount_cents   integer not null check (amount_cents > 0),
    refunded_cents integer not null default 0,
    unique (company_id, number),
    check (refunded_cents between 0 and amount_cents)
);

create table public.refunds (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references public.companies on delete cascade,
    invoice_id    uuid not null references public.invoices on delete cascade,
    amount_cents  integer not null check (amount_cents > 0),
    reason        text not null check (length(reason) between 1 and 300),
    asked_by      uuid not null references auth.users on delete cascade,
    asked_through uuid,  -- the assistant, if it was one
    asked_at      timestamptz not null default now(),
    approved      boolean,  -- null while it waits
    decided_by    uuid references auth.users on delete set null,
    decided_at    timestamptz,
    check ((approved is null) = (decided_at is null))
);
create index on public.refunds (invoice_id);
create index on public.refunds (company_id);

create table public.activity (
    id         bigint generated always as identity primary key,
    company_id uuid not null references public.companies on delete cascade,
    at         timestamptz not null default now(),
    person_id  uuid,
    through    uuid,
    action     text not null,
    about      text not null
);
create index on public.activity (company_id, id desc);

-- Who is asking? ----------------------------------------------------------------------------------------------------

create function private.my_companies(roles text[]) returns setof uuid
language sql stable security definer set search_path = '' as $$
    select company_id from public.members where person_id = auth.uid() and role = any (roles)
$$;

create function private.assistant() returns uuid
language sql stable set search_path = '' as $$
    select (auth.jwt() ->> 'client_id')::uuid
$$;
comment on function private.assistant is 'The assistant that this token belongs to. Null for a person at the page.';

create function private.session_open() returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select from auth.sessions where id = (auth.jwt() ->> 'session_id')::uuid and user_id = auth.uid())
$$;
comment on function private.session_open is
    'A token stays valid until it expires, also after signing out or disconnecting an assistant. This ends it at once.';

-- What the database does by itself ------------------------------------------------------------------------------------

create function private.refund_asked() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    new.company_id := (select company_id from public.invoices where id = new.invoice_id);
    new.asked_by := auth.uid();
    new.asked_through := private.assistant();
    return new;
end $$;
create trigger asked before insert on public.refunds for each row execute function private.refund_asked();

create function private.keep_a_manager() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    -- One change of the team at a time, so that two managers cannot remove each other at the same moment.
    perform from public.companies where id = old.company_id for update;
    if found and old.role = 'manager' and (tg_op = 'DELETE' or new.role <> 'manager') and not exists (
        select from public.members where company_id = old.company_id and role = 'manager' and person_id <> old.person_id
    ) then
        raise exception 'last_manager' using errcode = 'check_violation';
    end if;
    return case when tg_op = 'DELETE' then old else new end;
end $$;
create trigger keep_a_manager before update of role or delete on public.members for each row execute function private.keep_a_manager();

create function private.write_down() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
    action text; about text;
begin
    if tg_table_name = 'invoices' then
        action := case tg_op when 'INSERT' then 'invoice_added' else 'invoice_changed' end;
        about := new.number::text;
    elsif tg_table_name = 'refunds' then
        action := case when tg_op = 'INSERT' then 'refund_asked' when new.approved then 'refund_approved' else 'refund_declined' end;
        about := (select number::text from public.invoices where id = new.invoice_id);
    else
        action := case tg_op when 'DELETE' then 'member_removed' when 'INSERT' then 'member_added' else 'role_changed' end;
        about := case tg_op when 'DELETE' then old.name else new.name end;
    end if;
    -- When a whole company is deleted there is nothing left to write to.
    insert into public.activity (company_id, person_id, through, action, about)
    select id, auth.uid(), private.assistant(), action, about
    from public.companies where id = case tg_op when 'DELETE' then old.company_id else new.company_id end;
    return null;
end $$;
create trigger written_down after insert or update on public.invoices for each row execute function private.write_down();
create trigger written_down after insert or update on public.refunds for each row execute function private.write_down();
create trigger written_down after insert or update or delete on public.members for each row execute function private.write_down();

-- The rules -----------------------------------------------------------------------------------------------------------

alter table public.companies enable row level security;
alter table public.members enable row level security;
alter table public.invoices enable row level security;
alter table public.refunds enable row level security;
alter table public.activity enable row level security;

create policy "only while the session is open" on public.companies as restrictive for all to authenticated using ((select private.session_open()));
create policy "only while the session is open" on public.members as restrictive for all to authenticated using ((select private.session_open()));
create policy "only while the session is open" on public.invoices as restrictive for all to authenticated using ((select private.session_open()));
create policy "only while the session is open" on public.refunds as restrictive for all to authenticated using ((select private.session_open()));
create policy "only while the session is open" on public.activity as restrictive for all to authenticated using ((select private.session_open()));

create policy "see one's companies" on public.companies for select to authenticated
    using (id in (select private.my_companies('{manager,staff}')));

create policy "see one's team" on public.members for select to authenticated
    using (company_id in (select private.my_companies('{manager,staff}')) and (select private.assistant()) is null);
create policy "managers change roles" on public.members for update to authenticated
    using (company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null);
create policy "managers remove people" on public.members for delete to authenticated
    using (company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null);

create policy "see the invoices of one's company" on public.invoices for select to authenticated
    using (company_id in (select private.my_companies('{manager,staff}')));
create policy "change the note" on public.invoices for update to authenticated
    using (company_id in (select private.my_companies('{manager,staff}')));
create policy "managers add invoices" on public.invoices for insert to authenticated
    with check (company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null);

create policy "see the refunds of one's company" on public.refunds for select to authenticated
    using (company_id in (select private.my_companies('{manager,staff}')));
create policy "ask for a refund" on public.refunds for insert to authenticated
    with check (company_id in (select private.my_companies('{manager,staff}')) and approved is null);

create policy "managers see what was done" on public.activity for select to authenticated
    using (company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null);

/** A person decides about a refund, and never an assistant. Deciding again changes nothing. */
create function public.decide_refund(refund uuid, approve boolean) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
    wanted public.refunds;
begin
    if private.assistant() is not null or not private.session_open() then
        raise exception 'not_allowed' using errcode = 'insufficient_privilege';
    end if;
    select r.* into wanted from public.refunds r
    where r.id = refund and r.company_id in (select private.my_companies('{manager}')) for update;
    if not found then
        raise exception 'not_allowed' using errcode = 'insufficient_privilege';
    end if;
    if wanted.approved is null then
        if approve then
            update public.invoices set refunded_cents = refunded_cents + wanted.amount_cents
            where id = wanted.invoice_id and refunded_cents + wanted.amount_cents <= amount_cents;
            if not found then
                raise exception 'more_than_the_invoice' using errcode = 'check_violation';
            end if;
        end if;
        update public.refunds set approved = approve, decided_by = auth.uid(), decided_at = now() where id = refund;
        return approve;
    end if;
    return wanted.approved;
end $$;

-- Supabase opens new tables and functions to everybody who has the public key. Close them, then open what is needed.
revoke all on all tables in schema public from anon, authenticated;
revoke all on all functions in schema public from public, anon, authenticated;
revoke all on all functions in schema private from public;
alter default privileges in schema public revoke all on tables from anon, authenticated;
alter default privileges in schema public revoke all on functions from anon, authenticated;
alter default privileges revoke execute on functions from public;  -- without a schema, because PostgreSQL itself grants this one

grant usage on schema private to authenticated;
grant execute on function private.my_companies(text[]), private.assistant(), private.session_open() to authenticated;
grant select on public.companies, public.members, public.invoices, public.refunds, public.activity to authenticated;
grant update (role), delete on public.members to authenticated;
grant update (note) on public.invoices to authenticated;
grant insert (company_id, number, customer, note, amount_cents) on public.invoices to authenticated;
grant insert (invoice_id, amount_cents, reason) on public.refunds to authenticated;
grant execute on function public.decide_refund(uuid, boolean) to authenticated;

-- Documents: the first folder is the company ------------------------------------------------------------------------

insert into storage.buckets (id, name, public, file_size_limit) values ('documents', 'documents', false, 5242880);

create policy "documents only while the session is open" on storage.objects as restrictive for all to authenticated
    using (bucket_id <> 'documents' or (select private.session_open()));
create policy "see the documents of one's company" on storage.objects for select to authenticated
    using (bucket_id = 'documents' and (storage.foldername(name))[1] in (select c::text from private.my_companies('{manager,staff}') c));
create policy "add documents" on storage.objects for insert to authenticated
    with check (bucket_id = 'documents' and (select private.assistant()) is null
                and (storage.foldername(name))[1] in (select c::text from private.my_companies('{manager,staff}') c));
create policy "managers remove documents" on storage.objects for delete to authenticated
    using (bucket_id = 'documents' and (select private.assistant()) is null
           and (storage.foldername(name))[1] in (select c::text from private.my_companies('{manager}') c));
