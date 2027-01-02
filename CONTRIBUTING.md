# Contributing

Thank you for wanting to help. Three things help most:

1. **It did not work on your app.** Open an issue with the form [It did not work on my app](https://github.com/AhmedSec8/supabase-access-review/issues/new?template=not-working.yml). Best of all: a few lines of SQL that make a small app with the same habit. Every such habit becomes an app in [`tests/habits`](tests/habits), and from then on it is tested on every push.
2. **A result is wrong.** Use the form [A result is wrong](https://github.com/AhmedSec8/supabase-access-review/issues/new?template=wrong-result.yml).
3. **A weakness in this tool itself**, such as a key that ends up in a report: not as an issue, but as in [SECURITY.md](SECURITY.md).

Never attach keys, tokens, addresses of databases, or data of real people. A `results.json` holds the names of your tables and rules, so look at it before you attach it.

## Working on the code

```sh
git clone https://github.com/AhmedSec8/supabase-access-review.git
cd supabase-access-review
uv run pytest                  # what needs no Supabase
cd tests/habits && npx supabase@3 start && cd ../..
NEEDS_SUPABASE=habits uv run pytest -m habits
```

The other parts need `demo` (marker `supabase`) or `examples/bookings` (marker `bookings`) running instead. Before a pull request: `uv run ruff check .`, `uv run ruff format .` and `uv run mypy`. Only made-up data, in the tests and everywhere else.

## What is tested

- **Python** 3.10, 3.13 and 3.14, on Linux, Windows and macOS, without a Supabase.
- **Supabase CLI** the newest 3.x on every push, with the invoice desk, Bookings and the habit apps, and 2.122.1 for Basejump, whose `config.toml` is from before version 3. The Action starts 3.8.0 unless `cli` says otherwise.
- **Postgres** 17 in the apps of this repository, and 15 in Basejump.

Older versions may work, and are not tested. A hosted Supabase project is not part of the tests: it is made of the same parts as a local one.
