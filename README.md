# supabase-access-review

[![verify](https://github.com/AhmedSec8/supabase-access-review/actions/workflows/ci.yml/badge.svg)](https://github.com/AhmedSec8/supabase-access-review/actions/workflows/ci.yml) [العربية](https://github.com/AhmedSec8/supabase-access-review/blob/main/README.ar.md)

**Row level security can be switched on and still let the wrong people in.** This review signs in as each kind of person in your Supabase app, tries everything, and tells you what to repair before launch: people of another company, a new account, somebody who has left, and an AI assistant that works for one of them.

In the folder of your app, with `supabase start` running:

```sh
uvx supabase-access-review draft         # writes access.yaml: who can do what today
uvx supabase-access-review review --open # after you have corrected it to what should be
```

![Report: do not launch yet](https://raw.githubusercontent.com/AhmedSec8/supabase-access-review/main/docs/images/report-en.png)

**No terminal?** If your app was built with Lovable or a similar tool and is on GitHub, one file and a button are enough: [without a terminal](https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/NO_TERMINAL.md).

Sample reports from real runs, which open in your browser: [with four rules changed on purpose](https://ahmedsec8.github.io/reports/supabase-before.html#en), and [after the repair](https://ahmedsec8.github.io/reports/supabase-after.html#en).

## Is it for you?

| You want | Use |
|---|---|
| The known mistakes: row level security switched off, a view that runs with the rights of its owner, and more | [Security Advisor](https://supabase.com/docs/guides/observability/advisors), free in the dashboard of every project. Start there |
| A test you write yourself for a rule you know, so that a repaired mistake stays repaired | [pgTAP](https://supabase.com/docs/guides/local-development/testing/overview) |
| Your whole app tried against what **should** be allowed, with companies, roles, people who have left, files and AI assistants, over the API and in the database, with the rule to blame | this review |

What it does not check: payments, Edge Functions other than an assistant's, live updates (Realtime), what an assistant understands, and apps whose people sign in with Clerk, Auth0 or Firebase instead of Supabase Auth. Two other tools try the rules for each role too; [how they compare](https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/COMPARISON.md).

**What it takes.** Docker, Node.js and [uv](https://docs.astral.sh/uv/). The first start downloads about 2 GB for Supabase. On GitHub on 2 January 2027, a small booking app took 79 seconds for a first `access.yaml` and 110 seconds for a review, each with starting Supabase. On a computer where Supabase runs already, the review of the invoice desk takes about 11 seconds. [On which of nine apps of other people it works](https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/COMPATIBILITY.md).

## Try it

This starts the invoice desk, a small app with companies, roles, refunds, documents and an assistant, on your own computer:

```sh
uvx supabase-access-review demo --open
```

In a second window, in the same folder, review it:

```sh
uvx supabase-access-review review --project invoice-desk --policy invoice-desk/access.yaml --open
```

To stop Supabase and throw the data away, use the first line with `demo --stop` at the end. The page ends with Ctrl+C.

If you use it more often, install it: `uv tool install supabase-access-review`. Then the command is just `supabase-access-review`, as below. It also works with `pip install supabase-access-review` and Python 3.10 or newer.

## Review your own app

Start your project with `supabase start`, in the folder that has the `supabase/` directory. Then:

**1. Let it write a first table of permissions.** It reads how companies, roles and tables belong together, tries everything, and writes down what works today. What it could not do by itself is listed at the end of the file. It copes with many ways of building an app: roles in a table of their own, in the profile, in the token or as `is_admin`, companies or none, keys that nobody has told the database about. [40 small apps, each with other habits](https://github.com/AhmedSec8/supabase-access-review/tree/main/tests/habits), are part of the tests.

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

Functions, views, files and the tools of an assistant are added by hand. [Every part of the file](https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/POLICY.md).

**3. Review.**

```sh
supabase-access-review review --open
```

Apps without companies work as well, where every user has rows of their own: [`examples/bookings`](https://github.com/AhmedSec8/supabase-access-review/tree/main/examples/bookings) is one, built the way Lovable and similar tools do it.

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

[Basejump](https://github.com/usebasejump/basejump) is an open source base for apps with teams on Supabase. The review ran on it with a table of permissions written from its documentation: 480 checks, all as documented, and all 17 of its protections were noticed when they were taken away. [The file and how to repeat it](https://github.com/AhmedSec8/supabase-access-review/tree/main/examples/basejump). The same run is part of the tests on every push. The first table of permissions for it also comes out of `draft` without help.

## In a pipeline

`supabase-access-review init` writes `.github/workflows/access.yml` into your repository: it drafts a first `access.yaml` on GitHub while there is none, and then reviews every pull request against it. Or write it yourself:

```yaml
name: access
on: [pull_request, push]
permissions:
  contents: read
  actions: read         # for comment: to find the last review of the base branch
  pull-requests: write  # for comment: to write it
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: AhmedSec8/supabase-access-review@v0.2.1
        with:
          policy: access.yaml
          comment: true  # one comment in the pull request: what it opens, what it closes
```

Without `comment`, the result stays on the page of the run and in its artifact, and `contents: read` is enough. `task: draft` writes a first `access.yaml` instead of reviewing. If your `config.toml` is from before version 3 of the Supabase CLI, add `cli: 2.122.1`.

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

Mistakes that have nothing to do with permissions, live updates (Realtime), Edge Functions other than the assistant's, payments and limits against misuse. What an assistant *understands* is not judged, only what it *can* do. [How it works and where it ends](https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/METHOD.md).

`--site dist` also searches the finished pages of your app for a secret key of Supabase that should never be there.

## Development

```sh
git clone https://github.com/AhmedSec8/supabase-access-review.git
cd supabase-access-review
uv run pytest
```

Tests that need a Supabase are left out if none is running. Start one with `supabase start` in `demo` or in `examples/bookings`.

All people, companies and invoices are made up. This project is independent and not part of Supabase. MIT licence; the fonts in the report are [Arimo](https://github.com/googlefonts/arimo) and [Noto Naskh Arabic](https://github.com/notofonts/arabic) under the SIL Open Font License.
