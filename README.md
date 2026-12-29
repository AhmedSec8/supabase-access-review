# supabase-access-review

[![verify](https://github.com/AhmedSec8/supabase-access-review/actions/workflows/ci.yml/badge.svg)](https://github.com/AhmedSec8/supabase-access-review/actions/workflows/ci.yml) [العربية](README.ar.md)

**Who can reach what in a Supabase app?** Its users, people of another company, somebody who has just opened an account, somebody who has left, and an AI assistant that works for one of them.

You write down who may do what, in one short file. The review makes two companies and some people of its own in your project, signs them in, connects an assistant to each of them the way Claude or ChatGPT is connected, tries everything as everybody, and removes it all again. Then it writes a report in English and Arabic that says what to repair before launch, and which rule is to blame.

![Report: do not launch yet](docs/images/report-en.png)

Sample reports from real runs, which open in your browser: [with four rules changed on purpose](https://ahmedsec8.github.io/reports/supabase-before.html#en), and [after the repair](https://ahmedsec8.github.io/reports/supabase-after.html#en).

## Try it

You need [Docker](https://docs.docker.com/get-started/get-docker/), [Node.js](https://nodejs.org) and [uv](https://docs.astral.sh/uv/). This starts the invoice desk, a small app with companies, roles, refunds, documents and an assistant, on your own computer:

```sh
uvx --from https://github.com/AhmedSec8/supabase-access-review/archive/refs/heads/main.zip supabase-access-review demo --open
```

The first start downloads about 2 GB. In a second window, in the same folder, review it:

```sh
uvx --from https://github.com/AhmedSec8/supabase-access-review/archive/refs/heads/main.zip supabase-access-review review --project invoice-desk --policy invoice-desk/access.yaml --open
```

That takes about 10 seconds. To stop Supabase and throw the data away, use the first line with `demo --stop` at the end. The page ends with Ctrl+C.

If you use it more often, install it: `uv tool install https://github.com/AhmedSec8/supabase-access-review/archive/refs/heads/main.zip`. Then the command is just `supabase-access-review`, as below. It also works with `pip install` and Python 3.10 or newer.

## Review your own app

Start your project with `supabase start`, in the folder that has the `supabase/` directory. Then:

**1. Let it write a first table of permissions.** It reads how companies, roles and tables belong together, tries everything, and writes down what works today. What it could not do by itself is listed at the end of the file. It copes with many ways of building an app: roles in a table of their own, in the profile, in the token or as `is_admin`, companies or none, keys that nobody has told the database about. [38 small apps, each with other habits](tests/habits), are part of the tests.

```sh
supabase-access-review draft --title "My app"
```

**2. Correct it.** What works today is not what should work. Go through `access.yaml` line by line. Lines that let in the whole internet are marked with `TODAY`, and the command names those tables when it ends:

```yaml
roles:
  manager: {en: Manager}
  staff: {en: Staff}

tables:
  public.invoices:
    company: company_id
    example: {company_id: "{company}", number: 1, customer: "{mark}", amount_cents: 1}
    read: [manager, staff]
    add: [manager]
    change: {note: [manager, staff]}     # and no other column
    remove: []                           # nobody
    assistant: [read]                    # what an assistant may do for somebody who may do it
```

Functions, views, files and the tools of an assistant are added by hand. [Every part of the file](docs/POLICY.md).

**3. Review.**

```sh
supabase-access-review review --open
```

Apps without companies work as well, where every user has rows of their own: [`examples/bookings`](examples/bookings) is one, built the way Lovable and similar tools do it.

After a repair, run the same command again. The report then also says what has been repaired since, and what is still open.

## What it does differently

| | |
|---|---|
| **It asks twice.** | Over the project's address with a real token, like everybody on the internet, and in the database as the same person. A mistake that the API hides today is still a mistake. |
| **It names the rule.** | If something is open, it switches the rules off one by one, in a transaction that is rolled back, and says without which one it is closed. |
| **It checks assistants.** | It connects one through the project's own OAuth server and tries what its token opens, also at the app's own MCP server. An assistant should never get further than the person, and often less far. |
| **It checks what is over.** | Somebody who has left the company, a session that was signed out, an assistant that was disconnected. Supabase tokens go on working until they expire, up to an hour later, unless the app does something about it. |
| **It checks itself.** | Every protection is taken away once, also rolled back, to see whether the review notices. "All passed" means little if nothing would have failed. |
| **It says what it did not check.** | A refusal that proves nothing is reported as undecided and not as passed. As long as the project offers something that your file does not mention, the result is "not finished". |

## On an app that somebody else wrote

[Basejump](https://github.com/usebasejump/basejump) is an open source base for apps with teams on Supabase. The review ran on it with a table of permissions written from its documentation: 480 checks, all as documented, and all 17 of its protections were noticed when they were taken away. [The file and how to repeat it](examples/basejump). The same run is part of the tests on every push. The first table of permissions for it also comes out of `draft` without help.

## In a pipeline

This reviews every change before it is merged, and keeps the report:

```yaml
name: access
on: pull_request
permissions:
  contents: read
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: AhmedSec8/supabase-access-review@v0.1.2
        with:
          policy: access.yaml
```

If your `config.toml` is from before version 3 of the Supabase CLI, add `cli: 2.122.1`.

The exit code is 0 if nothing is in the way, 1 if something has to be repaired, 3 if something could not be decided and 2 if the review could not run.

## A project that is not on your computer

Best is a copy: a preview branch, a staging project, or your migrations on a local Supabase. If it has to be the project itself, name it in the environment, and say in the file who allowed the review:

```sh
export SUPABASE_URL=https://….supabase.co SUPABASE_PUBLISHABLE_KEY=… SUPABASE_SECRET_KEY=… SUPABASE_DB_URL=…
supabase-access-review review
```

```yaml
authorization: {en: "Allowed by the owner of the app, 3 January 2027, for the staging project"}
```

The address of the database is in the dashboard under Connect. Take the one of the **session pooler**, which works everywhere. The people of the review get in with a password, or with a link if your app has none.

The review adds accounts named `review-…@example.com` and one or two companies, works on these alone and removes them at the end. The secret key and the database login are needed for that, and are never written into a report. No rule is touched there and no table is locked, unless you add `--strength`. The tests run on a local Supabase, which uses the same parts as the hosted one. A run on a hosted project is not part of them.

## What it does not cover

Mistakes that have nothing to do with permissions, live updates (Realtime), Edge Functions other than the assistant's, payments and limits against misuse. What an assistant *understands* is not judged, only what it *can* do. [How it works and where it ends](docs/METHOD.md).

`--site dist` also searches the finished pages of your app for a secret key of Supabase that should never be there.

## Development

```sh
git clone https://github.com/AhmedSec8/supabase-access-review.git
cd supabase-access-review
uv run pytest
```

Tests that need a Supabase are left out if none is running. Start one with `supabase start` in `demo` or in `examples/bookings`.

All people, companies and invoices are made up. This project is independent and not part of Supabase. MIT licence; the fonts in the report are [Arimo](https://github.com/googlefonts/arimo) and [Noto Naskh Arabic](https://github.com/notofonts/arabic) under the SIL Open Font License.
