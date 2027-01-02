# On apps of other people

Ten open source apps built on Supabase, each started on a local Supabase, then a first table of permissions with `draft`, then a review with that table as it came out, uncorrected. This page says only whether that worked. What the reviews found about permissions is not published here, and was not passed on to anybody but the owner of this repository.

Measured on 2 January 2027 with the version of this pull request, on a computer with 4 processors. Times are for the commands of the review alone, not for starting Supabase.

## How they were chosen

Written down before choosing:

- an open source licence
- a folder `supabase/migrations`, as the code search of GitHub shows it
- a change in the last six months, so since 2 July 2026
- among those, the most stars

They were taken from the search of GitHub for `supabase` in the name, the description or the topics, sorted by stars. Left out: the code of Supabase itself (`supabase`, `supabase-community`), libraries, SDKs and lists, which are no apps, and Basejump, which is part of the tests already.

## The result

**3 of 10 work without a line written by hand. 1 needs a correction, and 6 do not work.** The aim was 7 of 10, and it is not reached.

| App | Licence | Stars | Commit | Result | draft / review | Why |
|---|---|---|---|---|---|---|
| [git-city](https://github.com/srizzon/git-city) | AGPL-3.0 | 6,032 | `bcc8972` | does not work | – | Supabase does not start: migration 136 needs the extension `dblink`, which a new local database does not have |
| [DeskcommCRM](https://github.com/melgarafael/DeskcommCRM) | MIT | 5,906 | `ccbc5b44` | does not work | – | Supabase does not start: a migration uses the table `contacts` before any migration has made it |
| [wacrm](https://github.com/ArnasDon/wacrm) | MIT | 5,347 | `f39a639` | works by itself | 52 s / 221 s | Stopped before this version: the app makes one account for each owner at sign-up, and a second one is refused |
| [grida](https://github.com/gridaco/grida) | Apache-2.0 | 2,760 | `3c4ef64` | works by itself | 58 s / 23 s | Stopped before this version: a table hung on one that had been left out. Its `config.toml` is from before version 3 of the CLI, so it was started with version 2 |
| [llmwiki](https://github.com/lucasastorian/llmwiki) | Apache-2.0 | 1,860 | `4d887e8` | needs a correction | 5 s / 8 s | It has migrations and no `config.toml`. After `supabase init` both ran, with no line of `access.yaml` corrected |
| [atomic-crm](https://github.com/marmelab/atomic-crm) | MIT | 1,538 | `7ebab3f` | does not work | – | New accounts only with an invitation: a trigger refuses every other one. The review cannot make its people, and `setup` cannot write an invitation before the account exists |
| [mvp-boilerplate](https://github.com/devtodollars/mvp-boilerplate) | MIT | 996 | `7b45088` | does not work | – | A trigger on new accounts needs the extension `pg_net`, which the migrations do not switch on. Every new account fails, also for the app itself on this computer |
| [open-bsp-api](https://github.com/matiasbattocchia/open-bsp-api) | Unlicense | 765 | `081b250` | works by itself | 63 s / 203 s | Stopped before this version, for the same reason as grida |
| [devtrack](https://github.com/Priyanshu-byte-coder/devtrack) | MIT | 485 | `7bc7344` | does not work | – | No `config.toml`. After `supabase init`, no table is offered over the API of Supabase: the app reaches its tables through a server of its own, so there is nothing for this review |
| [devhunt](https://github.com/MarsX-dev/devhunt) | MIT | 433 | `95ae954` | does not work | – | The migrations hold one function. The tables are in `supabase/dump.sql`, which `supabase start` does not read |

"Works by itself" means that `draft` wrote a first table of permissions and `review` went through to a report with it, without any change. A table of permissions straight from `draft` says what works today, so such a report is not yet a judgement of the app: somebody has to correct the table first.

## What changed because of it

Before this version none of the ten worked by itself. Two causes were in the review and are repaired, each with a small app of its own in [`tests/habits`](../tests/habits):

- **One account for each owner**, made by the app at sign-up (wacrm): the review now takes the account that the app has made for its person instead of adding a second one. [`owner.sql`](../tests/habits/owner.sql)
- **A table that hangs on one that was left out**, also two steps away (grida, open-bsp-api): it is now left out as well, with the reason, instead of stopping the whole draft. [`chain.sql`](../tests/habits/chain.sql)

Two more small changes: a project with only migrations and no `config.toml` is now told to run `supabase init`, and `init` also finds the `config.jsonc` that version 3 of the Supabase CLI writes.

Four of the six that do not work stop before the review starts, because the app's own migrations do not build a new database. That is not something the review can repair.
