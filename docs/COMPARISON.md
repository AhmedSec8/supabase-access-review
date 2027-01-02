# Compared with rlsautotest and supashield

Measured on 2 January 2027, on the three apps of this repository, on a local Supabase. Versions: supabase-access-review 0.1.2, [rlsautotest](https://github.com/unitautogen/rlsautotest) 0.7.1 from PyPI, [supashield](https://github.com/Rodrigotari1/supashield) 0.3.0 from npm. Each was used the way its own README says, with the setup that gave it the best result. The apps were not changed for any of them.

## The four rules changed on purpose in the invoice desk

These are the changes behind the [sample report](sample/before/report.html), the same as in `tests/test_review.py`. Each one lets somebody do something that they should not be able to do.

| What was changed | supabase-access-review | rlsautotest | supashield |
|---|---|---|---|
| Invoices: the reading rule became `using (true)`, so people of another company, a new account and somebody who has left can read them | found, with who and the rule | found by `lint` (`USING(true)`). Its access report did not mark it | found by `lint` (`USING expression is literally 'true'`). Its `test` skipped the table because of its foreign keys |
| Refunds: row level security switched off | found, with who | found by the report and by `lint` | found by `audit` and `coverage` |
| Documents: staff may remove files of their company, which only managers may | found, with the rule | not found. All cells for signed-in people in `storage.objects` were "unreliable" | not found. `test-storage` answered every attempt with an error, also with a file in the bucket |
| What was done: an AI assistant acting for a manager may read the log, which only the manager in person may | found, with the rule | not found. It has no idea of an assistant | not found. Even with the claim `client_id` in its scenario, `test` skipped the table, because it could not add a row of its own |

Both that neither other tool found are about a rule that is still there and still consistent, but allows one role or one kind of caller too much. A tool that only reads the rules cannot know what they should allow. supashield can be told what is expected, but its tests did not reach the table and the bucket.

### What the others do better

- **No file to write.** rlsautotest and supashield run without a table of permissions. supabase-access-review needs `access.yaml`, and the two changes that only it found are found only if the file says who may remove documents and what an assistant may do. Those parts are written by hand: a `draft` made from the intact invoice desk and then used on the changed one found the first two changes and not the last two, like the others.
- **Faster.** supashield answers in under half a second per command, rlsautotest in 2.5 to 5.5 seconds. supabase-access-review took 5.5 to 12.7 seconds, because it signs people in and asks over the API as well.
- **More about the database itself.** rlsautotest also lists functions with owner's rights, roles that bypass row level security, tables without `FORCE ROW LEVEL SECURITY`, policies without a `TO` clause and column grants that a wider grant undoes, and writes pgTAP tests to commit. supabase-access-review writes no pgTAP tests.

## Time, steps and false alarms

Time is for the command alone, with Supabase running and the tool installed. A false alarm is anything reported as a problem in an app that works as intended: the intact invoice desk, Bookings, and Basejump as its documentation describes it.

| | supabase-access-review | rlsautotest | supashield |
|---|---|---|---|
| **Invoice desk**, time to a first result | 11.0 to 12.7 s with its `access.yaml`. A new app: `draft` 4.9 s, then `review` 8.5 s | 4.4 to 5.5 s | 0.2 to 0.3 s per command |
| Steps by hand | a file to correct, and files and assistants to add to it | none | none for `audit` and `lint`. For `test`: `init`, then writing the expected answers by hand |
| False alarms, intact | 0 | the gate failed for `members`, all five tables "unreliable" (0 of 20 cells decided), 29 `lint` findings | 7 `lint` findings. Written expectations: 4 "critical", because an error other than a policy refusal counts as allowed |
| **Bookings**, time | 5.5 s. `draft` 3.4 s | 5.3 s | 0.2 to 0.4 s |
| False alarms | 0 | the gate failed for `profiles` and `user_roles`. `lint`: 14, one critical for the services that everybody may read on purpose | `lint`: the services that everybody may read, as critical. `audit`: the public bucket |
| **Basejump**, time | 11.1 s. `draft` 7.0 s | 2.5 s | 0.2 s |
| False alarms | 0 (480 checks, all as documented) | the gate failed for `accounts`, six tables "unreliable", 25 `lint` findings | none, but it found no table at all: they are in the schema `basejump`, and it looks in `public` only |

"Unreliable" in rlsautotest means that it could not decide a cell, mostly because the rules call functions of the app that it treats as opaque. It says so instead of passing them, which is honest, but on the invoice desk it left every cell undecided.

## What follows from it

supabase-access-review found two changes that let somebody do what they should not and that both other tools missed. The plan for version 0.2 continues with all of its parts. What the others do better is listed above and is not in dispute: they need no file, are faster, and rlsautotest looks at more of the database itself.

## Repeat it

```sh
cd demo && npx supabase@3 start
psql postgresql://postgres:postgres@127.0.0.1:54322/postgres -f ../docs/comparison/break.sql
supabase-access-review review --project . --policy access.yaml
rlsautotest --supabase --report && rlsautotest lint --schema public --db-url postgresql://postgres:postgres@127.0.0.1:54322/postgres
npx supashield@0.3.0 audit && npx supashield@0.3.0 lint
psql postgresql://postgres:postgres@127.0.0.1:54322/postgres -f ../docs/comparison/repair.sql
npx supabase@3 stop --no-backup
```

supashield reads `SUPASHIELD_DATABASE_URL`. The scenarios that were written for it, with what the invoice desk should allow, are in [`comparison/supashield-policy.yaml`](comparison/supashield-policy.yaml), and the people and the file that they need in [`comparison/supashield-fixtures.sql`](comparison/supashield-fixtures.sql).
