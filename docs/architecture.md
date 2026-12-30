# Architecture

music-librarian is a single Python package, `music_librarian`, with one command-line entry point. This page is a map for contributors.

## Layout

```
src/music_librarian/
├── cli.py           music-librarian <command>: dispatches to the modules below
├── importer.py      import: Inbox items → conversion → organize → enrich → split → dedupe
├── watch.py         watch: the long-running loop of the container, and the dashboard's server
├── scan.py          scan: the whole library's metadata read into the cache
├── tag.py           tag: tag fields rewritten, then the tracks filed again
├── cover.py         cover: an image put as an album's folder.jpg, then embedded into its tracks
├── delete.py        delete: tracks moved to the state folder's trash, with the folders left empty
├── repeats.py       the fields holding a value twice, kept once; those holding values that differ, reported
├── dates.py         the edition's year, alone, the one date a track holds
├── foreign.py       the tags other tools leave, removed: MusicBrainz's, AcoustID's, iTunes'
├── releasetypes.py  the release types aligned with their validated list
├── core/            what every command shares
│   ├── arguments.py the options every command takes: --root, --apply, --state-dir, --syslog
│   ├── files.py     audio extensions, junk files, emptied folders
│   ├── journal.py   one JSON line per move or tag change, so a pass can be undone
│   ├── lock.py      one --apply pass at a time, clean stop on SIGTERM/Ctrl-C, exit codes
│   ├── log.py       stdout, plus journald with --syslog, plus the run history
│   ├── runs.py      the run history: each pass's output and summary
│   └── state.py     where journals, the last pass date, the lock and the metadata cache live
├── organize/        organize and undo
│   ├── naming.py    target paths, see naming-rules.md
│   ├── scan.py      which files a pass reads, and their tags
│   ├── organize.py  the filing pass
│   └── undo.py      replaying a journal backwards
├── split/           split: credits holding several names, see splitting.md
│   ├── rules.py     which credits are split, kept or left for a decision
│   ├── review.py    --review: one credit at a time
│   ├── library.py   reading (through the metadata cache) and rewriting credits, the command frame
│   ├── decisions.py the decisions file
│   └── guests.py    the tracks kept as they are with a feat. in the title (feat-kept.txt)
├── dedupe/          dedupe: one artist spelled several ways, see dedupe.md
│   ├── similar.py   which names are grouped
│   ├── aliases.py   the aliases file
│   └── review.py    --review: one group at a time
├── enrich/          enrich: genres, ReplayGain, covers, lyrics on the whole library
│   ├── common.py    album folders under the targets, summary and exit code
│   ├── cover_files.py  each album's folder.jpg put in place from its best image
│   ├── covers.py    folder.jpg embedded into the tracks
│   ├── genres.py    genres aligned with the validated list
│   ├── lyrics.py    lyrics written into the tags
│   └── replaygain.py  the track gain measured with ffmpeg and written where there is none
├── editions/        an album's editions looked up from the dashboard: provider chain, ranking
│   ├── musicbrainz.py, discogs.py, itunes.py   one module per provider
│   └── covers.py    a sharper cover looked up for the cover review: matching, the largest kept
├── lyrics/          lyrics lookup: provider chain, matching
│   ├── awaited.py   the tracks whose lyrics are awaited (lyrics-awaited.txt)
│   ├── lrclib.py, musixmatch.py, netease.py   one module per provider
│   └── matching.py  is a provider's answer this recording?
├── media/           tags.py (genres, lyrics and covers in the tags), metadata_cache.py (each file's
│                    tags kept between passes), fields.py (every field tag and undo rewrite, in each
│                    format), credit_tags.py (album artist, artist, composer), artwork.py (image
│                    sizes, JPEG conversion), convert.py (FLAC → ALAC and its checks),
│                    export.py (a track as MP3, for a download), atoms.py (where moov sits in
│                    an MP4 file), faststart.py (moov moved ahead of mdat in existing MP4 files),
│                    tool.py (ffmpeg and ffprobe killed past a time limit)
├── deezer/          deezer: albums and playlists downloaded into the Inbox, see deezer.md
│   ├── config.py    the DEEZER_* settings and the arl kept, never shown
│   ├── kept.py      what the state folder keeps: the arl, its license token, its refusal, the extension's key
│   ├── client.py    every request to Deezer, 500 ms apart, with the arl cookie
│   ├── api.py       albums, playlists and tracks from the API and the pages' state, get_url
│   ├── crypto.py    the stream's Blowfish key and decryption
│   ├── download.py  a stream to a file, 10 attempts, and the cover
│   ├── tags.py      the tags and cover deezer-music-download wrote
│   └── staging.py   the hidden folder of the Inbox the albums wait in
├── physical/        physical: the albums of the Discogs collection marked PHYSICAL, see physical.md
│   ├── collection.py the collection read from Discogs, and the copy kept for the dashboard
│   ├── matching.py  which album of the library each release is
│   └── marks.py     the PHYSICAL word in a comment, and the dashboard's answers (physical.json)
├── playcounts/      playcounts: Lyrion's orphan play counts given back to tracks, see lyrion.md
│   ├── history.py   the orphans, the backfill and the DPSV, read and written in persist.db
│   ├── matching.py  how much an orphan's path looks like a track's
│   ├── journals.py  where the journals say a file went
│   ├── decisions.py the matches file
│   ├── review.py    --review: one orphan at a time
│   └── dpsv.py      the plugin's DPSV from the counts
├── integrations/    lyrion.py and plugin_counts.py (see lyrion.md)
└── web/             the dashboard served by watch --listen, see web.md
    ├── app.py       the app put together, the overview and the header's activity
    ├── security.py  the names it answers to, the forms' token, the headers of every response
    ├── common.py    what the pages share: times, strings, paging, refusals, the pass a form queues
    ├── server.py    waitress in a thread of watch
    ├── passes.py    the passes asked for, queued for the watch loop, and how each is built
    ├── history.py   the run history, a run's page and its output followed live, a pass stopped
    ├── library.py   the albums and tracks from the metadata cache, an album's fields and the edits of its form
    ├── albums.py    the library's pages, an album's page and the forms that queue its edits
    ├── thumbs.py    the covers the pages show, an album card's scaled down once and kept in the state folder
    ├── artists.py   an artist's page and its renaming
    ├── query.py     the library's search, condition by condition, over its tracks
    ├── reviews.py   the split, dedupe and genre reviews, one question per page
    ├── covers.py    the small covers review, a sharper cover looked up by hand
    ├── editor.py    the files of the reviews' answers edited as text
    ├── physical.py  what an album's page shows of its mark, and the review of the close Discogs releases
    ├── playcounts.py Lyrion's orphan play counts, one orphan per page, and its scan started
    ├── uploads.py   the files sent to the Inbox, in a hidden batch moved into it once complete
    ├── deezer.py    the Deezer dialog of the Inbox, the Deezer settings, and the Chrome extension's routes
    ├── failed.py    the items in the Inbox's _failed/, with their reason, put back into the Inbox or set aside
    ├── i18n/        the strings shown, one module per language (`fr.py`, `en.py`)
    └── templates/, static/
```

## Who runs what

| Trigger | Command | What it does |
|---|---|---|
| a drop in the Inbox has settled | `import` | files and enriches that drop, then splits and unifies its credits |
| every night (`--organize-at`) | `organize --since` | refiles the folders changed since the last full pass |
| every week (`--enrich-at`) | `enrich --rescan` | reads the whole library again, then fills genres, gain, covers, lyrics and release types, and applies the split decisions and artist aliases |
| every week (`--physical-at`), by hand, or the dashboard's Reviews page | `physical` | reads the Discogs collection, then marks the albums it holds and unmarks the others |
| by hand | `scan` | fills the metadata cache and prints the track count per genre and the embedded covers by smaller side, with `--tags` the names of the tags the tracks hold, format by format; writes the genre list from the library's genres when there is none |
| by hand, or the dashboard's Reviews page | `split --review`, `dedupe --review` | asks about the credits and names the library cannot settle |
| by hand, or an album's page of the dashboard | `tag PATH --set FIELD=VALUE` | rewrites tag fields of tracks, then files them where their new tags put them; the dashboard edits the lyrics and removes the ReplayGain through it too |
| by hand, or an album's page of the dashboard | `cover FOLDER IMAGE` | puts an image as the album's `folder.jpg`, then embeds it into its tracks |
| by hand, or the dashboard's **Run a pass** | `delete PATH` | moves tracks to the trash in the state folder, and removes the folders left empty |
| by hand, or the dashboard's Lyrion page | `playcounts`, `playcounts --review` | gives Lyrion's orphan play counts back to the library's tracks, asking about those no journal settles |
| by hand | `undo JOURNAL` | replays a pass backwards, moves and tag changes alike |
| by hand, the dashboard's Inbox or the Chrome extension | `deezer ID\|URL` | downloads into a hidden folder of the Inbox, then moves each album into it, for the next `import` |
| `watch --listen` | the dashboard | shows the passes running and the recent ones, the schedule and the Inbox; queues the passes asked for, which `watch` runs between its jobs |

The first three are run by **watch**, which reads the Inbox root every `--interval` seconds (30 by default). Each of its jobs keeps its own state (`Imports`, `NightlyOrganize`, and a `Weekly` for `enrich` and one for `physical`) and the loop ticks them in turn. With `--listen`, a fourth job comes first, `Requests`: the passes asked for from the dashboard, which its thread only queues; a request cuts the pause between two ticks short, so it starts within half a second unless a pass is running. A job that finds the lock taken (exit code 3) is not marked done and tries again on the next tick. The nightly and weekly jobs read their last pass date from the state folder, so a restart of the container does not run them twice.

## How a pass runs

### import: Inbox to library, all or nothing

1. **Wait for the copy to finish.** An item (an album folder or a loose file) must not have changed for `--settle` seconds (10 by default), otherwise it is reported `WAITING` and left for the next pass.
2. **Sort its files** into FLAC, ALAC or MP3, side files (jpg, pdf, lrc, cue) and junk. Any other audio format sends the item to `_failed/`.
3. **Build a work folder** in `_processing/`: FLAC converted to ALAC, one file per CPU at a time (`media/convert.py`: codec, duration within 0.1 s, tags and cover checked), the other files hard-linked (copied across disks), `cover.jpg` or `front.jpg` renamed `folder.jpg`. A failed check sends the item to `_failed/`.
4. **Ask organize, in a dry run, whether it would file all of it.** A single conflict or missing tag sends the whole item to `_failed/`.
5. **File it** through `organize_pass`, not interruptible: a stop request lets the whole item finish.
6. **Move the original** to `_done/YYYY-MM-DD/`, purged after `--keep-days` (7 by default).
7. **Enrich the target folders only** (genres, ReplayGain, cover, lyrics). A failed tool does not fail the import: the weekly pass catches it up.
8. **Cut the dates down to their year and remove the other dates** (`dates.py`), **remove the tags other tools leave** (`foreign.py`), **keep once the values their fields hold twice** (`repeats.py`), **then split and unify their credits** with `split` and `dedupe`, applying the decisions and aliases already taken (`--no-split`, `--no-dedupe` to skip them).

### organize: filing the Apple Music way

1. **Pick the files to read**: the whole root, the paths given, or with `--since` only the folders where a file's ctime is newer than `last_run`, then the whole folder.
2. **Read the tags through the metadata cache and compute the target** (see [naming-rules.md](naming-rules.md)). A file without enough tags is `SKIPPED` and its folder blocked. A title or an album holding several values or a `;` is `SKIPPED` too, so an import sends its item to `_failed/`, unless one of the titles is the one the file is named after (`repeats.named_title`): the import writes it in the work folder before filing, a hard-linked track copied first so the original stays intact. Another field holding values that differ is reported as `MULTIPLE`: the command then exits with code 2, but `organize_pass` does not, so an import is not refused for it.
3. **Hold back what is doubtful**: an album whose tracks disagree on the compilation flag, or a target already taken, is a `CONFLICT` and stays where it is.
4. **Leave alone what is already in place**, tolerating accents (NFC/NFD), case and truncated names, unless a folder spelled exactly as the target exists next to the variant: the file then joins it.
5. **Put the MP4 index first**: an `.m4a` file whose `moov` atom comes after `mdat` is rewritten in place with `moov` first, without re-encoding and without a journal entry, so Lyrion streams it as `alc`.
6. **Move files one by one**, each move written to the journal right after it happens, so an interrupted pass can still be undone. Side files follow their album only when every track of the folder goes to the same place and none was held back.
7. **Carry the Lyrion history over** for the moved files (see [lyrion.md](lyrion.md)), once Lyrion's scan has ended when its address is set; a failure leaves the moves done and exits with code 5.
8. **Ask Lyrion for a scan** with `--lyrion-rescan`, once the command ended, when audio files moved into the library (see [lyrion.md](lyrion.md#asking-lyrion-for-a-scan)); `watch` asks once per round of its jobs instead.

`last_run` only moves forward after a complete pass over the whole root.

### enrich: only what is missing or off

With `--apply`, the album folders are handed in batches of 20 to four modules run as subprocesses, in this order:

1. **`enrich.genres`** rewrites each genre to the spelling of the validated list (`genres.txt` in the state folder, which a scan of the whole library writes from its genres when there is none), aliases included. A genre the list does not know is reported `UNKNOWN` and left as is, for the genre review to ask about. An album's genre is never looked up during a pass: it is taken by hand from its editions, on its page.
2. **`enrich.replaygain`** measures the files without gain with ffmpeg (EBU R128) and writes ReplayGain 2.0 tags referenced to -18 LUFS.
3. **`enrich.covers`** embeds `folder.jpg` into the tracks whose embedded cover differs from it, byte for byte, declared as the JPEG or PNG it holds. One in another format (WebP, GIF, BMP) is skipped, an MP4 cover being only one of the two: `cover` converts it to JPEG. The `cover-files` step runs just before it, below.
4. **`enrich.lyrics`** looks up the files without lyrics (LRCLIB, then NetEase, Musixmatch if enabled) and writes them only when the provider's title, artist and duration (within 3 s) match the file; a credit of several artists matches name by name, a surname alone standing for the full name (`matching.artists_match`). Every file without lyrics is looked up on every pass, about 1.5 s each: a track whose lyrics no provider carries yet can be marked awaited from the dashboard (`lyrics-awaited.txt` in the state folder, keyed on its artist, title, album and duration), which only takes it out of the dashboard's list of tracks to sort out, and a track written lyrics or the mark below is no longer awaited. A provider that calls the track instrumental (LRCLIB's and Musixmatch's `instrumental` flag, NetEase's `nolyric` or `pureMusic`), checked like lyrics, gets `[Instrumental]` written as its lyrics, so the track counts as having some and is never looked up again. `--force` and `--clear` treat the mark as any lyrics, and existing lyrics give way to it only under `--clear`.

Before `enrich.covers`, the `cover-files` step (`enrich/cover_files.py`, in the pass's own process, over the whole library at once, left out with `enrich.covers` by `--no-covers`) makes sure `folder.jpg` holds the best image at hand, since `enrich.covers` takes it as the album's cover. For each album folder it takes the cheapest action that leaves the best image, comparing the smaller side of each image, and counting an embedded cover only as a JPEG (the largest among the album's tracks, its size read from the metadata cache): `keep` when `folder.jpg`, whatever its case, is a JPEG and the tags hold nothing larger by 10 px or more; `upgrade` when they do, the one case that replaces a `folder.jpg`; `rename` when another image is a JPEG no worse than the tags, renamed `folder.jpg`; `from-tags` when the tags beat it, or the folder only holds images of other names, `folder.jpg` then written from the tags' bytes and the other images kept (a box set holds several sleeves); `png-from-tags` when the image is a PNG and the tags are as large, else `png-convert`, the PNG converted with ffmpeg and kept; `empty-from-tags` when the folder holds no image; `impossible` when nothing anywhere holds a cover, counted in the summary. The image used is the first by name in `RANKS` (folder, cover, front, albumart, albumartsmall, album, artwork, art, sleeve, case, scan, thumb), each name exact then as a prefix not followed by a lowercase letter (`cover-front.png`, not `covers.jpg` nor `artist.jpg`), the larger file at equal rank, so a booklet scan never comes before a `cover.jpg`. Its format is read from its bytes, not its name. A `folder.jpg` replaced, upgraded or holding no JPEG, goes to `covers/` in the state folder as `cover`'s does. Every image written is staged in `covers/`, read back, moved beside `folder.jpg` under a hidden name, read back again (a JPEG of the expected size, else `ERROR` and the folder is left), then renamed `folder.jpg`; each move is journaled, so `undo` puts the folder back as it was. Its dry run lists each action but `keep`, and converts nothing.

Each step is announced with its rank (`ENRICH   (lyrics)  step 5/10`), and each batch ends on a `PROGRESS` line: the batch and folders done, the time spent on the tool and the time left, extrapolated from the folders done. A step that rewrites tags in the pass's own process logs one every 500 tags instead (`credit_tags.rewrite_tags`), and reads each file back into the metadata cache as soon as its last tag is written, so a stop leaves the cache as the files stand. The modules' per-batch summaries are not shown: their counts are added up into one summary per tool, with the time it took, and the final summary adds up, step by step, the counts that say what the pass does or would do (`enrich.WORK`: tags to rewrite, albums to look up, files without gain…), with the time of the whole pass: the dashboard shows a run's last summary, so its card names the work and not the folders walked. On a stop request the current batch finishes, the tool's summary so far is shown and the rest waits for the next pass. `dates.py`, `foreign.py`, `repeats.py`, `split` and `dedupe` then run over the whole library. `dates.py` cuts a whole date (`2011-05-02`, or Apple's `2011-05-02T07:00:00Z`) down to its year, the one date a track holds, and removes the original and recording dates (`TDOR`, `TORY`, `TRDA`, `ORIGINALDATE`, `ORIGINALYEAR`, `RECORDINGDATE`, and a FLAC `YEAR` beside a `DATE`), Lyrion showing the original year of an MP3 or a FLAC that holds one instead of the edition's (`--no-dates` to leave them). The dates removed are journaled as `NAME=value`, as the ReplayGain is, so `undo` writes them back, but a `TRDA`: mutagen writes ID3v2.4, which has no such frame. A track without a year, or with one that is no date, is counted and left for the dashboard. The conversion of a FLAC writes its `YEAR` as `©day` only without a `DATE`. `releasetypes.py` writes each release type in the spelling of `state/release-types.txt`, the genre list's format (`releasetypes.DEFAULT` without the file), and reports a type it does not know as `UNKNOWN` (`--no-releasetypes` to leave them). It fills a track without one with its album's, the album being its folder: the type its other tracks agree on, or, for an album of no typed track, `editions.release_type_of`: the type the editions named by its Discogs id, MBID or barcode give, else those of its very title and number of tracks, MusicBrainz' and Discogs' before iTunes', which calls any release without suffix an album. The lookups are made `LOOKUP_BATCH` albums at a time, each batch written before the next, so a stop loses one batch at most; a dry run, and the dashboard's "apply the answers" (`releasetypes.run`), only count them. A type outside the list is not written (`UNLISTED`); the tracks left without one are counted, for the dashboard, and looked up again on the next pass. `import` runs it on the folders it files, the lookups only with its enrichment. `foreign.py` removes the tags other tools leave, as `tags.is_foreign` names them: MusicBrainz's ids (any name starting with `MusicBrainz`, `UFID:http://musicbrainz.org`), AcoustID's and MusicIP's, iTunes' CD lookup (`iTunes_CDDB_*`), Sound Check (`iTunNORM`), `Encoding Params` and its `ITUNES*` copies, the MP4 atoms of a purchase (`apID`, `ownr`, `purd`, `cnID`…), and the sort names (`soar`, `soaa`, `soal`, `sonm`, `soco`, `TSOP`, `TSO2`, `TSOA`, `TSOT`, `TSOC`, `ARTISTSORT` and the like); the gapless `iTunSMPB` and `pgap` stay. Lyrion matches an artist and an album by their MusicBrainz id before their name, so a stray or wrong id splits or merges them. It cuts a sort name on `;` and pairs its parts with the credit's names by position, the last track scanned setting an artist's sort, so a sort name left behind by a split or an alias sorts the artist wrongly; without one, Lyrion sorts by the name, articles left out. The conversion of a FLAC no longer copies these tags either. Which tracks hold one is read from the tag names of the metadata cache, one line per album folder; each tag removed is journaled as `key=value` (an MP4 value that is not text as `key@<data type>=<hex>`), so `undo` writes it back as it was. Without the ids, an album's editions and covers are looked up by barcode or by name, and `dedupe` no longer groups two spellings by their id nor keeps homonyms apart by it (`--no-foreign` to leave them). A complete pass then drops the files gone from the library from the metadata cache.

A dry run reads only the metadata cache and the library's folders, never the network nor ffmpeg, and calls each module once over the whole library. What is decided locally is shown change by change: the genres the list aligns, the cover files put in place, the covers to embed, the years cut, the other dates removed, the foreign tags removed, the values held twice kept once, the credits split and the aliases applied. What needs a lookup or a measure is counted, with the time it would take: the files to measure (their duration at 100 times real time per CPU) and the files whose lyrics to look up (1.5 s each, the `--delay` of 0.5 s included). The summary adds those times up, tool by tool. These rates are rough: a slow disk, a busy provider or a NAS CPU can double them. `enrich.lyrics --look-up` looks the lyrics up in a dry run anyway; the dashboard looks up one track's lyrics on its own, to fill its box on the album's page.

### split: credits holding several names

1. **Read the credits through the metadata cache**: album artist, artist and composer of every file under the paths given (the whole root by default).
2. **Gather the known names** from every file of the library in the cache: each album artist, and each artist or composer without a separator, plus the names the decisions file vouches for.
3. **Settle each credit holding a comma, a slash, an `&` or a feat.** (see [splitting.md](splitting.md)): a decision wins; a known name is kept (`GUARDED` when it is a feat. or its fragments are all known too); any other waits for a decision. An artist tag whose names hold the album artist but not first waits for one too (`ORDER`).
4. **Rewrite the tags** with `--apply`, each change journaled with its old value, and write the credits newly awaiting a decision to the decisions file. `--review` asks about them instead, writing the decisions file only.

### dedupe: one artist spelled several ways

1. **Read the credits through the metadata cache**, cut on `;` as Lyrion does, each name rewritten by the aliases file.
2. **Group the likely duplicates** (see [dedupe.md](dedupe.md)): same name once normalized, same MusicBrainz id, one typo apart, or a partial name. Names with different MusicBrainz ids, or declared different, are never grouped.
3. **Rewrite the variants** the aliases file names with `--apply`, each change journaled. `--review` asks about the groups instead, writing the aliases file only. A renamed album artist is moved by the next `organize` pass.

### tag: fields rewritten, then filed again

1. **Read each track** given (or under each folder given) directly, not through the cache, and plan its changes: a value already there is left, a genre takes the validated list's spelling, and an edit made against values the track no longer holds (`seen`, which the dashboard passes) is `REFUSED`. Tracks outside the library are skipped.
2. **Write the fields** with `--apply` through `media/fields.py`, each change journaled with its old values. The lyrics are one of them for the dashboard, logged by their number of lines; a track given lyrics is no longer awaited (`lyrics/awaited.py`). The ReplayGain is another, which only `replaygain=` empties: every `REPLAYGAIN_*` tag goes, journaled as `NAME=value` so that `undo` writes them back, logged by the track gain; the track's snapshot then has no gain, so the next `enrich` measures it again.
3. **File the folders of the edited tracks** with `organize_pass`, in the same journal, all or nothing like import. A dry run hands organize the tags as they will be (`Options.overrides`), so it lists the exact moves, conflicts included.

### cover: an album's folder.jpg replaced

1. **Check the image**, converted to JPEG with ffmpeg when in another format, and the album folder, which holds tracks directly.
2. **Move the album's `folder.jpg` out** with `--apply`, whatever the case of its name, to `covers/` in the state folder, then move the image in from there as `folder.jpg`, both moves journaled, so `undo` brings the previous one back.
3. **Embed it into the tracks** whose embedded cover differs, as `enrich.covers` does. These writes are not journaled: after an undo, the next `enrich` embeds the previous `folder.jpg` again.

### delete: tracks taken out of the library

1. **List what goes**: the tracks, refused when they changed since the dashboard showed them (size and time); the side files (`SIDE_EXT`) of a folder left without any track, only when it holds nothing of another kind; the folders this empties. A path holding the whole library is refused.
2. **Confirm** with `--apply`: the number of tracks typed back, or `--yes`. The dashboard confirms on its own pages, before it queues the pass.
3. **Move the files** to `trash/<date>-<id>/` in the state folder, under their path in the library, each move journaled, so `undo` brings them back; junk files are deleted. The play counts stay in Lyrion under the old path: an undo finds them again, otherwise they are orphans for `playcounts`.
4. **Empty the trash**: once a day, `watch` (its `Trash` job) deletes for good what went there over 30 days ago (`TRASH_DAYS`), under the lock. Undoing such a pass is then `REFUSED`, file by file.

### playcounts: Lyrion's orphan play counts

1. **Read the orphans** in `persist.db`, opened read-only: the entries of either table with plays, skips or a rating, for a file of the library that is gone.
2. **Settle each one**: the track a journal's moves lead its file to, else the one whose path is its own but for case, else the track the matches file names, else it waits for `--review` or stays ignored; one answered "delete" has its entries deleted. A dry run shows the waiting ones with their best match.
3. **Write** with `--apply`, in one transaction after a backup copy, only when there is something to write: each settled orphan merged into its track (see [lyrion.md](lyrion.md)), the plugin's counts kept at a carry-over and lost since given back, the plays copied where Lyrion or the plugin counts none while the other does, and with `--dpsv` the DPSV of every track. These writes are not journaled.

### physical: the albums of the Discogs collection

1. **Read the collection** of the owner of `DISCOGS_TOKEN` (`/oauth/identity`, then every page of folder 0, one request a second at most, the edition lookup's limit shared), and keep it in `state/physical-collection.json` for the dashboard, dry run included. A collection that cannot be read stops the pass before anything else.
2. **Read the albums through the metadata cache**, one per folder: album artist, album, the comment and the Discogs id of each track.
3. **Match each release to an album** (see [physical.md](physical.md)): by id, by name once normalized, else by the dashboard's answer about a close album; the close ones not answered are `REVIEW`, the releases of no album `ABSENT`.
4. **Write** with `--apply`: `PHYSICAL` added to the comment of each track of an album a release matches and taken out of every other track's, and the release's id in the tracks that hold none, each value read from the file again and each change journaled. An album under question is left as it is; an empty collection unmarks nothing; Discogs is never written to.

### undo

`undo JOURNAL` replays a journal backwards: moves, then tag changes. A tag change followed by a move of the same file, as `tag` journals them, is checked where the file went, and restored where the undone moves bring it back. A file that is missing, whose original place is taken, or whose tag changed since, is `REFUSED` rather than forced. The restores are journaled too, and carried over to Lyrion like any move.

### The metadata cache

The metadata cache (`media/metadata_cache.py`, `metadata.db` in the state folder) holds one snapshot per music file: its text tags (an MP4 freeform tag or an MP3 `TXXX` one under its name in lower case, unless it bears the name of a field of the library's own, an ID3v2.3 `TRDA` as `trda`, which mutagen otherwise drops, and an MP3's `COMM` frame without a description as `comment`, as the other formats name it), duration, whether it has lyrics and ReplayGain, the hash and size of its embedded cover, and for an MP4 file whether its `moov` atom comes after `mdat`. The names of the tags the file holds, without their values (`tags.tag_names`: an MP4 atom, an ID3 frame with its owner, description and language, never the data, email or address a frame's own key holds, a Vorbis comment in lower case), are read with the snapshot and kept apart, in the `tag_names` table, which the dashboard never loads, `scan --tags` counts and `foreign.py` reads; a snapshot whose names were not read with it, or under another `NAMES_VERSION`, is read again. A snapshot is read again only when the file's size, mtime or ctime changed, so after one full read (`scan`, or any first pass) `organize` and the enrichment tools only open the files that changed. A pass that writes or moves files leaves the cache as the library then stands (`metadata_cache.read_back`, or `cache.snapshot` in a tool that holds the cache open): the files it wrote are read again, and a moved file's snapshot follows it while its mtime and size are the ones read, a move changing only its ctime. Files outside the library, such as an Inbox item being imported, are read directly and never cached. The tools run as separate processes, possibly at the same time as a manual run: SQLite serializes their writes. The cache is state, not the library, so dry runs fill it too. `scan --force` and `enrich --rescan` read every file again; the weekly `enrich` of `watch` runs with `--rescan`, so a stale snapshot never outlives a week.

### The run history

Each pass is kept in the state folder, whichever way it was started: one row in `runs.db` (command, origin `cli`, `watch` or `web`, for `watch` its trigger: `start`, `inbox`, `daily` or `schedule`, apply, start and end, exit code, summary, host and pid, and the options of a dashboard request) and its output in `runs/<id>.log`, the 200 latest only. The commands' `main` and the jobs of `watch` run their pass through `runs.recorded`, which tees the pass's `Log` into the file; the passes called within it (`scan` under `enrich --rescan`, `organize_pass` under `import`, `split_pass` and `dedupe_pass`) write to the same run, and `enrich` passes on the output of its tool processes line by line. The summary is the `key: value` lines of the last `--- … ---` section that has any. Each row also keeps the host and pid of its process: a run with no end whose process is gone from this host shows as interrupted, and `watch` closes the unfinished runs of its host as it starts, since its pid may be the one of the watch killed before it. A pass that found the lock taken did nothing and is not kept; one that crashed keeps its traceback and no exit code. The `--review` modes are not recorded: they only write the decisions and aliases files.

## Conventions

- Every command is a dry run without `--apply`, but `watch`, which applies the passes it runs: its own, and the dashboard's once their dry run is applied.
- `organize`, `import`, `enrich`, `split`, `dedupe`, `playcounts`, `deezer`, `physical` and `delete` each parse their arguments in `main(argv)` into an `Options` dataclass, then do the work in `run(opts, log)`. Commands call each other through these functions, never by building an argument list: `watch` builds the options of each pass once, at startup.
- Only one `--apply` pass runs at a time, through a lock in the state folder that `run` takes. The lock is not reentrant: `import` files through `organize_pass`, the unlocked function under `organize.run`, while it holds the lock itself, and `import` and `enrich` call `split_pass` and `dedupe_pass` the same way. `deezer` takes no lock: it writes only to a hidden folder of the Inbox, then moves into it.
- A stop request (SIGTERM from `docker stop`, or Ctrl-C) lets the current file operation finish, then stops. A second Ctrl-C stops at once.
- Exit codes: 0 OK, 2 something was skipped or failed, 3 another pass holds the lock, 4 stopped before the end, 5 the Lyrion carry-over failed; `deezer` also gives 1 when it could not download at all.
- Imports inside the package are absolute: `from music_librarian.core.lock import STOP`.
- The tests mirror the package under `tests/`.
