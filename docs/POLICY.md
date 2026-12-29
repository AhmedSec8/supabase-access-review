# The table of permissions, `access.yaml`

Everything that is not permitted in the file has to be refused. What the file does not mention at all is not passed over: a table without row level security or with something to see is a finding, and as long as there is anything else the result is "not finished".

`supabase-access-review draft` writes a first version. The complete examples are [the invoice desk](../demo/access.yaml) with companies and an assistant, [Bookings](../examples/bookings/access.yaml) without companies, and [Basejump](../examples/basejump/access.yaml).

```yaml
format: 1
title: {en: My app, ar: تطبيقي}
```

Titles are for the report. Write `en`, `ar` or both.

## Roles and people

```yaml
roles:
  manager: {en: Manager}
  staff: {en: Staff}
```

Use the names that your database uses, in small or capital letters. If one has a space in it, call it `Super_Admin` here and let `join` say what the database calls it. Besides them there are three words for who may do something:

| | |
|---|---|
| `self` | the person the row belongs to, and nobody else with the same role. Needs `belongs_to` |
| `signed_in` | everybody with an account |
| `anyone` | everybody, also without signing in |

Under `add` these three are about rows in one's own name. `self` permits them wherever the person may see what the row hangs on, such as a comment on a ticket, and `signed_in` also where not. Adding something in the name of somebody else is only permitted to a role that is named.

The review makes one person for each role in a first company, the same in a second one, somebody who works for both, somebody with an account and nothing else, and somebody who had the first role and lost it.

## How the review makes its companies

```yaml
setup:
  company: insert into public.companies (name) values ({mark}) returning id
  join: insert into public.members (company_id, person_id, role) values ({company}, {person}, {role})
  leave: delete from public.members where company_id = {company} and person_id = {person}
  clean: delete from public.companies where id = {company}
  forget: delete from public.profiles where id = {person}
```

| | |
|---|---|
| `company` | adds a company and ends with `returning id`. Leave it out if your app has no companies |
| `join` | gives a person a role |
| `check` | whether the person has the role now, with yes or no. Some apps have a trigger that silently keeps roles from being changed. Then the review tries once more with nobody signed in, as from the dashboard, and says so if that does not help either |
| `leave` | takes it away. Without it nobody is tried who has left |
| `clean` | removes the company. Only needed if its table is not under `tables` |
| `forget` | removes what your app makes for a new account by itself, if that keeps the account from being deleted |
| `account` | what people tell your app when they sign up (`user_metadata`), if it does not accept an account without it: `account: {company_name: "{mark}", role: "{role}"}`. The usual names, such as `full_name` and `username`, are always there |
| `email` | the address of a person, if your app only lets some in: `email: "{mark}@my-company.com"`. Nothing is sent to it |

These run as the owner of the database. Values are passed beside the SQL and never put into it.

If the company of a person stands in their profile, let `join` write it there:

```yaml
  join: insert into public.profiles (id, company_id, role) values ({person}, {company}, {role}) on conflict (id) do update set company_id = excluded.company_id, role = excluded.role
  leave: update public.profiles set company_id = null where id = {person} and company_id = {company}
```

If the role stands in the token, write it to where the token takes it from. People sign in after `join`, so it is in there:

```yaml
  join: update auth.users set raw_app_meta_data = raw_app_meta_data || jsonb_build_object('role', {role}::text) where id = {person}
  leave: update auth.users set raw_app_meta_data = raw_app_meta_data - 'role' where id = {person}
```

In all of the file these places are filled in: `{mark}` is a text that is found nowhere else, `{company}` the id of the company, `{person}` the person it is about, `{role}` their role, `{manager}` the person with that role, `{colleague}` a second person, for something between two people such as an offer (this one tries nothing, because the file cannot say what the other side may), `{number}` a number that no other company has, and `{public.invoices}` the id of the example of another table, which has to stand above. If its key has several columns, name one: `{public.invoices.number}`.

## Tables

```yaml
tables:
  public.invoices:
    title: {en: Invoices}
    company: company_id
    example: {company_id: "{company}", number: 1, customer: "{mark}", status: draft}
    read: [manager, staff]
    add: [manager]
    add_with: {company_id: "{company}", number: 2, customer: "{mark}"}
    change: {note: [manager, staff], status: [manager]}
    change_to: {status: sent}
    remove: []
    assistant: [read]
```

| | |
|---|---|
| `company` | the column with the company of a row. The review then also tries to move a row to the other company |
| `example` | a row to work on. It needs a place such as `{mark}` or `{company}`, so that it can only be about the review |
| `row` | instead of `example`: how to find the row that adding a company or an account has made, such as `{id: "{company}"}` |
| `belongs_to` | the role of the person the row belongs to, for tables in which people have rows of their own |
| `read`, `add`, `remove` | who may do it |
| `add_with` | what a person sends to add a row, if it is not the same as the example. Leave out what only the database may set, and give another value where two rows cannot have the same. Always write it beside `row`, or adding is not tried and the result is "not finished" |
| `change` | who may change which column. All others are closed. `change: [manager]` means: whatever can be changed at all |
| `change_to` | the new value for a column, such as a status. Without it the review looks for one that the column accepts |
| `assistant` | what an assistant may do for somebody who may do it. Nothing, if it is not there |

Adding is tried twice by everybody: in the name of the person in `add_with`, and in one's own. So for the table that says who belongs to a company, write `add_with: {company_id: "{company}", person_id: "{person}", role: manager}`. It shows whether somebody can let themselves in.

Rows can only be named by a primary key, so a table without one goes under `leave_out`.

## Views

```yaml
  public.invoice_totals:
    row: {company_id: "{company}"}
    read: [manager]
```

A view stands among the tables, below those it is made of, with `row` and `read` only. `row` says how to find a line about the company in it.

## Functions

```yaml
functions:
  public.decide_refund:
    with: {refund: "{public.refunds}", approve: true}
    call: [manager]
    shows: "{public.refunds}"
    assistant: false
```

A function counts as used if it changed something in the listed tables, or if its answer contains what `shows` says. Without `shows` that is `{mark}`. Write `shows: true` for one that answers with yes or no. If a function repeats what it was given even when it does nothing, name something else.

## Files

```yaml
files:
  documents:
    path: "{company}/{mark}.txt"
    read: [manager, staff]
    add: [manager]
    change: []          # put another file in its place
    remove: [manager]
    assistant: [read]
  photos:
    belongs_to: staff
    path: "{person}/{mark}.txt"      # a folder for each person
    read: [self]
    add: [self]
    remove: [self]
```

The name is the storage bucket. In a public bucket everybody can read whatever the rules say, so write `read: [anyone]` if that is on purpose.

## Assistants

```yaml
assistant:
  door: /functions/v1/assistant
  tools:
    list_invoices:
      with: {company: "{mark}"}
      call: [manager, staff]
```

With `assistant: {}` the review connects one through the OAuth server of the project (`auth.oauth_server` in the configuration in `supabase/`) and tries its token on tables, functions and files. With `door` and `tools` it also calls the tools of your own MCP server, as an assistant and without a token. If nothing answers there, or a tool has another name, it says so and stops before it tries anything.

## Old sessions

```yaml
sessions: {signed_out: ends, disconnected: ends, left: ends}
```

`ends` means that a token from before has to stop working at once. `expires` accepts that it goes on until it expires, which is how Supabase works by itself, and the report says for how long. `left` is about somebody who has lost the role: if your app writes the role into the token, the old one is as good as before until it expires. Without this part it is `expires` for signing out and `ends` for the other two.

## The rest

```yaml
schemas: [public]
leave_out:
  public.newsletter: {en: Everybody may subscribe, and nobody can read it}
authorization: {en: "Allowed by the owner, 3 January 2027, for the staging project"}
```

`schemas` is what your project offers over its API. `leave_out` names tables, views, functions and buckets that are open on purpose, each by its name alone and with the reason: `public.has_role`, without what the function takes. The report shows it, and says if strangers can read something in there today. `authorization` is needed for a project that is not on this computer, also for a draft: write it into a file and pass that with `--start`.
