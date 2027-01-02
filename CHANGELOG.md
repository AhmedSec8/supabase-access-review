# Changes

## 0.2.1, 2 January 2027

The picture and the links of the page on PyPI work. The program is the same as 0.2.0.

## 0.2.0, 2 January 2027

- **Install by name.** `uvx supabase-access-review` and `pip install supabase-access-review`. The release publishes the wheel and the source package there through Trusted Publishing, with no stored secret, and tries both first.
- **A first table of permissions on GitHub.** The Action takes `task: draft`. `supabase-access-review init` writes a workflow that drafts while there is no `access.yaml` and reviews once there is one. [Without a terminal](docs/NO_TERMINAL.md), for apps built with Lovable and the like.
- **The result inside the pull request.** With `comment: true`, one comment that says what the change opens, what it closes and what could not be decided, against the last review of the base branch.
- **More apps of other people.** The draft takes the company that an app makes for each owner at sign-up, and leaves out every table that hangs on one it had to leave out, instead of stopping. A project with only migrations is told to run `supabase init`, and `config.jsonc` of version 3 of the Supabase CLI is found. [Nine apps, and on which it works](docs/COMPATIBILITY.md).
- **Measured against rlsautotest and supashield**, including what they do better: [the comparison](docs/COMPARISON.md).
- A local `.env` in `supabase/functions` can no longer end up in the package.

## 0.1.2, 29 December 2026

- The first table of permissions marks with `TODAY` the lines that let in the whole internet or everybody with an account, and the command names those tables when it ends.
- `leave_out` refuses a name that it would never match, such as a function written with its arguments.

## 0.1.1, 26 December 2026

- The sample reports open in the browser.
- The listing says what is tested.

## 0.1.0, 25 December 2026

The first version: a table of permissions in one file, a draft of it out of the database, a review of tables, views, functions, files and assistants as every kind of person, over the API and in the database, the rule to blame, how much of it the review would notice, and a report in English and Arabic.
