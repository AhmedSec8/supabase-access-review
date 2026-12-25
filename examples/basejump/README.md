# Basejump

[Basejump](https://github.com/usebasejump/basejump) (MIT) is a base for apps with teams on Supabase, written by others. [`access.yaml`](access.yaml) says who may do what in it, written from its documentation and the comments in its migrations.

```sh
git clone https://github.com/usebasejump/basejump
cd basejump
git checkout 7a1f95ccef74eb2e638d5e4233b66b6cbbe175e6
npx supabase@2 start
cd ..
supabase-access-review review --project basejump --policy access.yaml --open
```

The `config.toml` of Basejump is from before version 3 of the Supabase CLI, so version 2 starts it.

Result on 25 December 2026: 480 checks, all as documented, and all 17 protections were noticed when they were taken away for a test. The tables of Basejump are in a schema that the API does not offer. So they are tried in the database, and the functions that the API does offer are tried over both.

Its tests in the repository ask the database only. That a token goes on working after signing out is how Supabase works by itself, and the report mentions it.
