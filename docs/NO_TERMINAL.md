# Without a terminal

For an app that was built with Lovable or a similar tool and is connected to GitHub. Everything happens on the GitHub website, and the review runs on a computer of GitHub with a Supabase of its own, built from the migrations in your repository. Your real project is not touched, and no key is needed.

## 0. Does your repository have `supabase/migrations`?

Open your repository on GitHub, then the folder `supabase`, then `migrations`. It should hold files that end in `.sql`.

Not every such repository has them. On 2 January 2027 we looked at 20 public repositories made with Lovable that use Supabase, found through the code search of GitHub: 14 had files in `supabase/migrations`, and 6 had none. Without them the review cannot build the database, and this page does not help yet. Then the tables exist only in your Supabase project, and the way in is the one for [a project that is not on your computer](../README.md#a-project-that-is-not-on-your-computer), which needs a terminal.

## 1. Add one file

In your repository: **Add file**, **Create new file**. As the name, type `.github/workflows/access.yml`, and copy this into it:

```yaml
name: access

on:
  pull_request:
  push:
    branches: [main, master]
  workflow_dispatch:
    inputs:
      task:
        description: "auto: draft while there is no access.yaml, and review once there is one"
        type: choice
        options: [auto, draft, review]
        default: auto

permissions:
  contents: read

jobs:
  access:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: AhmedSec8/supabase-access-review@v0.2.1
        with:
          task: ${{ inputs.task != 'auto' && inputs.task || (hashFiles('access.yaml') == '' && 'draft' || 'review') }}
          project: .
          policy: access.yaml
```

Then **Commit changes**. If `supabase` is not at the top of your repository but in a folder, write that folder after `project:`.

## 2. Let it write a first table of permissions

**Actions**, then **access** on the left, then **Run workflow**, and **Run workflow** again. As long as there is no `access.yaml`, it writes a first one. In our trial it took about a minute and a half.

Open the run when it has a green tick. Its page says which tables are open to more people than the app's own, and what it could not find out by itself, such as files and functions. Below, under **Artifacts**, download **access-report**. The `access.yaml` is in it.

## 3. Correct it

The file says what works **today**, which is not the same as what should work. Go through it line by line, and first through the lines that end with `# TODAY`: these let in the whole internet, or everybody who opens an account.

- `anyone`: everybody, also without signing in
- `signed_in`: everybody with an account
- `self`: only the person the row belongs to
- a role, such as `admin`: only people with it
- `[]`: nobody

Open the file in any text editor. What each part means: [the table of permissions](POLICY.md).

## 4. Put it into the repository

**Add file**, **Upload files**, choose your `access.yaml`, and **Commit changes**.

## 5. The review

**Actions**, **access**, **Run workflow** once more. Now it reviews. The page of the run says whether something has to be repaired, and the whole report, in English and Arabic, is in **access-report** under **Artifacts**: open `report.html` in your browser.

From now on it runs on every pull request by itself, and on every change of `main`.

To see the result as a comment in each pull request, with what the change opens and closes against `main`, add `comment: true` under `policy:`, and replace `contents: read` with:

```yaml
permissions:
  contents: read
  actions: read         # to find the last review of main
  pull-requests: write  # to write the comment
```

A pull request from a fork of your repository gets no comment, because GitHub does not let it write. The result is on the page of its run all the same.
