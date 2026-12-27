# Lyrion history

[Lyrion Music Server](https://lyrion.org) (formerly Logitech Media Server) keys play counts and ratings on each file's URL. When a file is renamed, Lyrion's next scan creates a fresh entry for the new path and leaves the old one orphaned: the history is lost.

With the carry-over on, every move made by `organize`, `import` or `undo` is reported into Lyrion's `persist.db`, so the history follows the file. The history left behind by a rename made outside a pass is given back by [`playcounts`](#orphan-play-counts).

## Setting it up

Two settings, both required:

| Variable | Option | Meaning |
|---|---|---|
| `LYRION_PERSIST_DB` | `--lyrion-db` | Path to Lyrion's `persist.db` |
| `LYRION_MUSIC_ROOT` | `--lyrion-root` | The library root as Lyrion sees it (its own mount point, e.g. `/music`) |

Without `LYRION_PERSIST_DB`, the carry-over is off.

With Docker Compose, set these in `.env`:

```bash
LYRION_PREFS_DIR=/srv/lyrion/prefs   # the folder holding persist.db
LYRION_MUSIC_ROOT=/music
```

The whole prefs folder is mounted, not just the file: SQLite also writes `persist.db-wal` and `persist.db-shm` next to it.

The Alternative Play Count plugin must be installed. Its `alternativeplaycount` table is updated along with Lyrion's own `tracks_persistent`, and the carry-over fails if that table is missing.

## Waiting for Lyrion's scans

A scan keeps `persist.db` locked for long stretches, and the changes of a pass can start one (the AutoRescan plugin). With Lyrion's address, an applied pass asks it whether it is scanning and waits for the end:

| Variable | Option | Meaning |
|---|---|---|
| `LYRION_URL` | `--lyrion-url` | Lyrion's address, e.g. `http://lyrion:9000`; no waiting without it |
| `LYRION_USER`, `LYRION_PASSWORD` | `--lyrion-user` | Login, when Lyrion asks for one; the password is read from the environment only |
| `LYRION_SCAN_POLL` | `--scan-poll` | Seconds between two looks at a scan (default 5) |
| `LYRION_SCAN_TIMEOUT` | `--scan-timeout` | Seconds a scan is waited for (default 900) |
| | `--no-wait-scan` | No waiting, whatever the address |

The question is the JSON-RPC query `rescan ?` (`POST /jsonrpc.js`), whose `_rescan` is 1 during a scan, or else the `rescan` field of `serverstatus`.

- **Before changing files** (`organize`, `import`, `tag`, when there is something to do): the pass waits, then goes on even if the scan outlasted the wait. Only a file already in the library counts: an import that files only what it brings from the Inbox, files Lyrion does not know, starts at once.
- **Before the carry-over**, and before `playcounts` writes: a scan that outlasts the wait leaves the database alone. The carry-over then [fails](#when-it-fails) and is retried from the journal.
- **Lyrion out of reach**, or an answer that cannot be read: a `WARNING`, and the pass goes on without waiting.
- **A dry run** never asks Lyrion.

A stop request (SIGTERM, Ctrl-C) ends the wait.

## Asking Lyrion for a scan

Lyrion's AutoRescan plugin starts a scan whenever files change, in the middle of a pass. With `LYRION_RESCAN`, music-librarian asks for the scan itself once a pass ends, so the AutoRescan plugin can be turned off and Lyrion's scheduled scan, every night, kept to catch up on the rest:

| Variable | Option | Meaning |
|---|---|---|
| `LYRION_RESCAN` | `--lyrion-rescan` | `1` asks Lyrion for a scan once an applied pass moved audio files into the library, or deleted some; needs `LYRION_URL` |

- **What calls for a scan**: an applied `import`, `organize`, `tag` or `undo` that moved or added audio files in the library, the carry-over done or not. Tags changed without a move (`enrich`, `split`, `dedupe`, `tag --no-refile`) wait for Lyrion's scheduled scan.
- **When**: once the whole pass ended, the enrichment of an import included, so that Lyrion reads the files as the pass left them. In `watch`, once per round of its jobs, however many passes moved files, those queued from the dashboard included.
- **What is asked**: `rescan`, Lyrion's scan of new and changed files, after the carry-over: the history already has the new paths when Lyrion reads them, and [the plugin's refresh](#the-plugins-refresh-after-a-scan) finds the files it knows.
- **Lyrion already scanning**: a command waits for the end of that scan as above, then asks (unless `--no-wait-scan`, then it leaves the files to Lyrion's next scan). `watch` does not wait: it asks again on its next round, until the scan ended.
- **Lyrion out of reach**: a `WARNING`, and the files are left to Lyrion's next scan.
- **Followed on the dashboard**: with `--listen`, `watch` follows a scan it asked for, and one a pass waits for, reading the step from `serverstatus` (`progressname`, `progressdone`, `progresstotal`) every `LYRION_SCAN_POLL` seconds, until it ends or for `LYRION_SCAN_TIMEOUT` at most; the dashboard's header shows what was last read.

The dashboard's **Lyrion** page also starts a scan at any time, with or without `LYRION_RESCAN` (see [web.md](web.md#lyrion)).

## What happens to an entry

Entries are looked up by `urlmd5`, the MD5 of the file URL. For each moved audio file, in both tables:

- **No entry for the old path**: nothing to do (`no history` in the summary).
- **No entry for the new path yet**, the usual case: the old entry takes the new URL (`renamed`).
- **Both exist**, because Lyrion already scanned the new path: the old entry is merged into the new one, then deleted (`merged`). Counts (`playCount`, `skipCount`) are summed, dates (`lastPlayed`, `lastRated`, `lastSkipped`) keep the latest, `rating`, `prevRating` and `musicbrainz_id` keep the new entry's value when it has one, `added` keeps the earliest, and the plugin's `dynPSval` comes from the entry with the most plays and skips.

URLs are built the way Lyrion writes them: `file://` + the Lyrion root + the path relative to the library, percent-encoded except for `-_.!~*()/:@&=+$,[]`.

## The plugin's refresh after a scan

Some 20 seconds after each scan, Alternative Play Count deletes its entries whose file Lyrion does not know and adds an empty one for each new file. A carry-over made before Lyrion scanned the new path is therefore lost in the plugin's table when a scan that missed the file ends in between: the track keeps Lyrion's plays and has none of the plugin's, nor an orphan.

So each applied carry-over keeps the plugin's counts of the tracks it moved in `lyrion-plugin-counts.json`, in the state folder, for 30 days. The next applied carry-over, even of a pass that moved nothing, and the next applied `playcounts` give them back to an entry found with fewer plays and skips than kept (`Lyrion plugin restored` in the summary, `RESTORE` in `playcounts`): its plays and skips made since are added, its `dynPSval` is the one kept. An entry the plugin has not added again waits. When a pass that moved nothing cannot write them, a `WARNING` says so and the next pass tries again. Without counts kept, the backfill of [`playcounts`](#orphan-play-counts) gives the track Lyrion's plays; its skips are lost.

## Safety

- Lyrion can keep running. All updates of a pass happen in one short `BEGIN IMMEDIATE` transaction. A busy database is waited for up to 60 seconds, and a carry-over that still finds it locked is tried again four times, after 5, 10, 20 and 40 seconds, asking about a scan before each try.
- Before writing, the database is copied to `$MUSIC_LIBRARIAN_STATE/lyrion-backups/persist-YYYYMMDD-HHMMSS.db`, WAL included. The 14 most recent copies are kept; the copy of a write that failed is removed.
- In a dry run, the database is opened read-only and the summary shows what would happen.

## When it fails

A failed carry-over never undoes the moves. The pass exits with code 5 (2 if it also had conflicts or skipped files), and the summary prints the command that retries it from the journal:

```bash
music-librarian organize --lyrion-replay /state/journal/20261019-020000.jsonl --apply
```

## Orphan play counts

`playcounts` gives back the history a carry-over could not follow: files renamed by hand or by another tool, or before the carry-over was set up. It takes the same two settings.

```bash
music-librarian playcounts             # dry run: what would be written, the orphans awaiting an answer
music-librarian playcounts --review    # answer the orphans, in a terminal
music-librarian playcounts --apply     # write to persist.db
```

An **orphan** is an entry for a file of the library that is gone, with plays, skips or a rating, in `tracks_persistent`, in the plugin's `alternativeplaycount` or in both: neither table follows a rename, and one can have followed where the other did not. Entries of streams and of files outside the library are left alone. Each one is settled in turn by:

- **a journal**: when the moves of the journals in the state folder lead the orphan's file to a track of the library, it is given to that track without a question (`JOURNAL`);
- **its case**: when a track's path is the orphan's own but for case or the way accents are encoded, and only one is, it is given to that track without a question (`CASE`);
- **a match**: the track picked for it with `--review`, kept in `playcount-matches.json` in the state folder until it is applied (`MATCH`). A match whose track left the library since is `SKIPPED`, and the pass exits with code 2;
- **its deletion**: answered "delete" with `--review`, for a file gone for good, its entries are deleted from both tables (`DELETE`);
- **nothing yet**: it waits (`WAITING`, shown in a dry run with its best match), or was ignored in the review and is never asked about again.

`--review` shows the orphans one at a time, the most played first, each with the five tracks whose path looks most like its own: the note out of 100 weighs the title for 70, the artist folder for 20 and the album for 10, plus 5 when both have play counts within 20 % of each other. A number picks a track, `i` ignores the orphan, `d` marks it to delete, Enter leaves it for later, `u` takes the previous answer back. The dashboard's **Lyrion** page asks the same questions and queues the pass (see [web.md](web.md#lyrion)).

A settled orphan is merged into its track as a carry-over does, in each table where it has an entry: the entry takes the track's URL, or is merged into the track's entry and deleted. An orphan with no entry of the plugin's has Lyrion's plays added to the plugin's entry for the track, the latest play kept, and that entry's `dynPSval` computed again from its counts.

The pass also does two repairs:

- **Backfill** (`BACKFILL`, `--no-backfill` to skip it): a track Lyrion counts no play for while the plugin counts some gets the plugin's play count and last play. And the reverse (`to the plugin`): a track the plugin counts no play for while Lyrion counts some gets Lyrion's, and its `dynPSval` is computed again. That is what [the plugin's refresh](#the-plugins-refresh-after-a-scan) leaves behind when no counts were kept.
- **DPSV** (`DPSV`, only with `--dpsv`): the plugin's `dynPSval` of every track is computed again from its plays and skips. The table does not keep the order of the events, so the value is exact for a track never skipped only: for the others it replaces the plugin's own value by an estimate.

The safety is the carry-over's: one short transaction after a backup copy, taken only when there is something to write. These writes are not journaled, so `undo` does not take them back: the backup copy does.
