# How it works, and where it ends

## One attempt

For every table, column, view, function, bucket and tool, each kind of person tries what can be tried: read, add, change, move to another company, remove, call. Adding is tried in the name of the person of the example and in one's own name. Moving is also tried by somebody who works for both companies, because a rule that only asks where a row is lets exactly this person take it along.

1. **Over the API**, with the public key and the person's own token, exactly like the app or anybody who copies the token out of the browser.
2. **In the database**, in the role and with the claims of the same token, and always rolled back. This also tries to change or remove without naming a row, which the API does not permit and which is held by other rules. A rule that is there only for this attempt keeps all rows but the example out of it.

An answer is not believed. After each attempt the rows of the review are read by the owner of the database and compared. Whatever was changed is put back before the next attempt, with everything that hangs on it, also in tables that are not in the file. Work of the other company in its own rows is no finding, and with `self` neither are rows of one's own. So a request that is answered with an error and still changed something is found, and one that is answered with "204 No Content" and did nothing is not a finding. The same holds for a trigger that refuses nothing and silently keeps the old value, or writes the time itself.

## Data that was there before

Before the review adds anything, it notes the keys of all rows in the tables it has to do with, in a schema of its own, `supabase_access_review`, that nobody else may use and that is removed at the end. A row from this list is never removed. Some apps give something of others to every new account, such as the next free invitation, or count something in a row that the example points to. What was given to the review goes back at once, as it was.

If a review is stopped by force, or the computer goes down with the database, these notes are still there. The next review reads them, removes what is left of the one before and gives back what the app had given to it. If somebody has emptied and filled the tables in between, a company with the number 1 may be another one by then, so it is only removed if it still has the name that the review gave it. In a table without any key nobody can tell a row that the app has given away from one that somebody has removed since. It comes back then, and the report says so.

On your own computer all other rows are put back as they were too, at the end, and the review says in which tables. So do not work in the app at the same time. On a project elsewhere nobody can know who has changed them, so the review touches nothing there and says which rows that it has pointed to are different now. What stands in the rows is not kept there for longer than the connection lasts. Of a table with more than 50,000 rows only the keys are noted.

A function of the app is first called where nothing of it stays, and if it would give rows of others to the review, such as the next free task, it is not called over the API and the report says "not decided". Any other effect that your functions have on the outside, such as sending an e-mail, is real: the review calls them.

An account of the review is known by a mark that only the project sees, and not by its address.

The own rows are looked for after every attempt, so large tables take time: about 12 seconds for the invoice desk, and under two minutes with half a million invoices of others beside it.

## When a refusal counts

A refusal can mean that somebody may not, or that the attempt was wrong. So a refusal only counts if the same attempt works for somebody permitted, or for the owner of the database. Otherwise the report says "not decided". The same holds if something other than a permission was in the way, such as a value that has to be unique. Rules are checked before constraints, so a constraint of the same table that is named in the answer proves that the rules had let it through. A column that was sent with a value and is empty all the same does not: then a trigger has taken it away, such as the company of somebody who has none. So does a key of another table that keeps a row from being removed. If the API does not answer at all, a refusal by the database is not enough either.

Before and after, every token is shown to the project. If one does not work, the review stops, because everything would be refused then. In a long review, people sign in again before their token expires.

## Which rule is to blame

In a transaction that is rolled back, each permissive policy of the table is set to `false`, one at a time, and the attempt is repeated. The one without which it fails is named. If there are several and none of them alone is enough, the report says so. On a project that is not on your computer this is not done without `--strength`, and the report names all rules that could be the one.

## Would it notice?

In the same way every policy is opened, first its `using` and its `with check` alone and then both, and row level security is switched off once for each table. Each time the refused attempts run again until one gets through. The number in the report is how many of these were noticed. One that was not is no proof of a gap: often another rule or a missing grant holds as well. It is a measure of the table of permissions and of the review together, on this database.

This takes an exclusive lock on one table after the other, for some milliseconds. So it is only done without asking on a project on your own computer. `--strength` switches it on for another one.

## How bad

| | read | anything else |
|---|---|---|
| Without signing in, with a new account, or from another company, also through an assistant | critical | critical |
| Somebody who has left | high | high |
| Another role, or a colleague with the same role | medium | high |
| An assistant that goes further than permitted, or was disconnected | medium | high |
| A session that was signed out | low | medium |
| Only in the database, because the API refuses it | low | low |
| Writing into the table that says who has which role | | critical |

Something permitted that does not work is high as well: people cannot do their work. Everything but "low" is for before the launch.

## What is not covered

- Mistakes that are not about permissions, such as foreign code in a page, payments, passwords, e-mails and limits against misuse.
- Edge Functions and servers of the app, unless they are the assistant's. Live updates (Realtime).
- What an assistant says or whether text in a document can mislead it. The review checks what its token can do. That is the limit that holds even if it is misled.
- What a function does in tables that are not in the file. It is put back and removed, and does not count as something that was done.
- Conditions on the content, such as "only as long as the invoice is a draft". The example is one row in one state. For another state, add a second review with another example.
- Apps whose people do not sign in with Supabase Auth, but with Clerk, Auth0 or Firebase. The review cannot make accounts there.
- Apps in which nothing opens without a second factor. The people of the review have none, so everything would look too closed.
- Views are only read, also if one could write through them.
- The number of a row itself, such as `id`, is not tried to be changed. Keys that point to a person or another table are, and so are the parts of a key with several columns.

## What it leaves behind

Nothing that you can see. Accounts, companies, rows and files are removed, also if you stop the review half way, and whatever could not be removed is named. That is also looked for in tables that no key leads to, so rows that your app has written into a log of its own are named and stay. If the program is killed, the next review finds the notes and removes what was not there before. A row of others that the app had given to it is given back or set free. If it has to belong to somebody, it stays with the account of the review, and both are named. Only one can run on a project at a time. Supabase keeps a line for a removed assistant with the time of its removal. Numbers of identity columns go on from where the review left them.
