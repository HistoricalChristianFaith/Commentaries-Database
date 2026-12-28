# Data for the iPhone app

The iPhone app carries its own copy of the commentaries and the King James text. The **Publish app data** workflow
sends it a new copy, on the 1st of every month (09:17 UTC) and whenever you start it by hand. Nothing here runs when you
push: `main.yml` still does that for the website. Every release is a full copy, about 43 MB, not just the changes.

## Publish

1. On GitHub: **Actions > Publish app data > Run workflow**. Leave the branch on `master`.
2. Leave the boxes empty and press the green button. Expect 5 to 10 minutes.
3. Read the summary on the run's page: what changed, which fathers most, and every check.

It uses the newest commit on `master`, and `kjv.sqlite` from Commentaries-Interface. If the texts are the same as last
time, it says so and publishes nothing. Phones ask once a day, and download on Wi-Fi.

**To look first,** tick **Dry run**. It does everything except publish.

**Red run?** Nothing was published and phones keep what they have, unless the summary says it isn't clear. Read the
reason, then just run it again. An unfinished release is harmless.

## Publish although a check failed

**Removed texts are not a failed check.** They go out like any other change, so after a large removal do a dry run first
and read which fathers lost most.

The checks do stop a release in which more than 25% of the texts changed or many became very short (limits: top of
`check_app_db.py`). If that was the intention, run it again with the reason under **override_reason**. The summary records it. It can't override a damaged database, a wrong
layout or text the build script rejects.

## Modern authors

Fathers with `modern_author=true` in their `metadata.toml` (C. S. Lewis, for example) are left out of the app. Summaries that
mention them stay, with the name as plain text instead of a link. The run's summary says how many texts were left out.

## Undo a bad release

Phones only ever accept a higher number, so publish the older texts again:

1. Open the [history of the manifest](https://github.com/HistoricalChristianFaith/Commentaries-Database/commits/app-data/v1/manifest.json)
   and copy `source_commit` from the last good version.
2. Run the workflow with it under **commit**. If a check fails because so much changes back, add an override reason.
3. Correct `master` before the next normal run.

Commits from before 28 December 2026 don't mark modern authors, so undoing to one of them puts those texts back in the app.

This doesn't bring back an older `kjv.sqlite`: correct that in Commentaries-Interface and publish again. Don't edit or
delete the `app-data` branch, its manifest or the newest `app-data-...` releases by hand.

## How it works

| What | Where |
|---|---|
| The app asks | `historicalchristian.faith/app/v1/manifest.json`, which redirects to the next line |
| Manifest | `v1/manifest.json` on the `app-data` branch: version, address, size and checksum |
| Data | a prerelease named `app-data-<version>`; the newest three are kept |

- The version is the date (UTC) as `20270115`, or the last version plus one. A number is never used twice. It must be higher
  than the one inside the app, so after an app update with new texts, the first release that counts is on a later day.
- The release is uploaded, downloaded again and compared before the manifest changes, in one step, at the very end.
- `main.yml` deletes the "latest" release on every push. GitHub never counts a prerelease as latest, so ours is safe.
  Never untick "pre-release" on one.

## Files

`build_app_db.py`, `check_app_db.py`, `xz_file.py`, `schema.sql` and `data/` are copies: they belong to the app's
repository, and its `tools/sync_publisher.sh` updates them. Change them there. `publish.py`, `github_api.py` and the tests
belong here. Never put a `.toml` file in this folder: `compile_data.py` would read it as a commentary.

```
python3 -m pytest .github/app-data                        # 20 seconds, against a pretend GitHub
python3 .github/app-data/publish.py --dry-run --work out  # the real data, 3 minutes; leaves the files in out/
```

These need Python 3.12, `rtoml` and, for the tests, `pytest`. A local dry run uses the commit you have checked out.
