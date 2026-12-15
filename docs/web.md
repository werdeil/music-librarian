# Dashboard

`watch --listen [HOST:]PORT` serves the dashboard while it watches the Inbox (port 8080 in the compose file, `WEB_PORT` for the host's port, `MUSIC_LIBRARIAN_LISTEN` when `--listen` is not given). It shows the library and what is left to fix in it, the passes and their output, and the questions the passes cannot settle alone; it edits an album's tags and adds music to the Inbox. The pages are in `web/templates/` and `web/static/`, their strings in `web/i18n/`.

## Rules

- **`watch` applies**: its own passes and the dashboard's are applied, `--apply` being accepted and doing nothing; only the commands run by hand stay dry runs without it.
- **A dry run first**: a pass is queued as a dry run, and applying it queues the same command again, planning anew. An album's form previews itself before **Apply**, and the cover review shows the candidate beside the album's cover before replacing it, both queued applied; an album page's **Undo** is applied at once. Act at once, without a pass: the Deezer download, an upload, a failed import retried or set aside, and every answer.
- **`watch` runs the passes**, between its own jobs and under the lock (`web/passes.py`). A request that finds the lock taken is dropped; a restart drops the queue.
- **Every pass is journaled**, so it can be undone from its run's page or with `undo`.
- **An edit carries what the page showed**: a field changed in between, by a pass or another tagger, is refused (`REFUSED`).
- **Answers write files in the state folder, never tags**; a pass applies them.
- **The network**: a dry run never makes the requests its applied pass would make again. A lookup asked by hand reaches the network outside a pass: one track's lyrics, an album's editions, a sharper cover, the Deezer arl; none writes to the library, and what it keeps goes to the state folder. The Discogs collection is read from the copy the last `physical` pass kept.
- **Pages never wait**: the album list, the review queues and the Lyrion orphans are built in the background (`web/library.py`), again when the metadata cache changes, which every applied pass updates with what it changed; until then a page shows its progress and reloads by itself (`/built`). A rebuild parses again only the rows of the cache written since the last one (`library.Snapshots`), and the album list works out again only their tracks and albums (`library.Kept`): the snapshots and what is made of them are shared between builds, never to be changed in place. What the pages derive from a new album list (the awaited tracks laid over it, the home page's figures, the counts of the searches, the physical review's questions, the review counts) is worked out in the build's thread before any page sees it (`Index.followers`), and kept for the last two builds (`common.ByBuild`), so a page still served the previous one never makes it work out again. The answer files a page counts from (decisions, aliases, the genre list, the questions put off, the Discogs collection kept) are read again only once their time, size or inode changes (`common.read_kept`), and the run history once `runs.db` or its WAL does.
- **A GET changes nothing**: a browser that reads speculation rules fetches a page as the pointer rests on its link (`SPECULATION` in `web/app.py`), so whatever changes is a POST carrying the page's token.
- **What the browser keeps**: a URL that carries the version of what it serves (`v`: the time of a static file, of the album's `folder.jpg`) is kept a year; an embedded cover alone is asked again after 5 minutes, as rewriting it in place changes no time. An album list shows each cover as a thumbnail of 400 px at most (`/library/thumb`), made from the album's `folder.jpg` once and kept in `thumbs/` in the state folder while that file keeps its time (`web/thumbs.py`); after each build of the album list a thread makes those missing and drops those of folders gone. Text is sent gzipped.
- **Names**: a pass shows by its short name (`commands` in `web/i18n/`), never by its command or flags; only a run's output stays as the command wrote it.
- **Languages**: French or English after the browser, English by default; `fr.py` and `en.py` hold the same keys, which a test checks.

## The overview

Four cards, **Albums**, **Tracks**, **Genres** and **Artists**, each with its figures and a row per check with something left, opening where it is fixed:

| Card | Checks |
|---|---|
| Albums | tracks without an embedded cover, small covers, inconsistent albums, years to fix, Discogs releases to match |
| Tracks | without ReplayGain, without lyrics to review, repeated values, feat. in the title, Lyrion's orphan play counts |
| Genres | outside the validated list, without genre |
| Artists | credits to split, artists to unify |

A review switched off leaves its card's count. Then **Operations**: add music, run a pass, and the schedule of `watch` with each pass's last and next run.

## Passes and history

**Run a pass** offers the import, the reorganization, the tag update (a box per step), the library read and, with `DISCOGS_TOKEN`, the Discogs sync; the credit split, the artist merge and the genres run from the Reviews page, `playcounts` from the Lyrion page or its card there. A run's page follows the output live, then offers to apply a dry run or undo an applied pass; a library read changes nothing in the library, so it is shown read only, with nothing to apply (`history.READ_ONLY`). A pass is stopped from its page or the header's pill: it ends the file it is on, as on `docker stop`. The history keeps the 200 latest runs; a run is marked checked from its page, an import only once the items it left in `_failed/` are retried or set aside.

| Status | Meaning |
|---|---|
| Running | no end recorded, its process alive or in another container |
| OK | exit code 0 |
| To check | exit code 2: something skipped, refused or failed |
| Stopped | exit code 4 |
| Failed | any other exit code |
| Interrupted | crashed or killed without an end recorded |

## The library

The albums of the metadata cache, their tracks, or their artists, searched without case or accents. An artist is a name the album artist, artist and composer tags credit, cut on `;` as Lyrion does and kept as spelled; the artists' view matches the words against the name alone, among the tracks the advanced search keeps (`library.find_artists`), and the names it lists are downloaded as tab-separated text with their counts (`artists.tsv`), read from the cache, nothing written. **Advanced search** keeps the tracks by conditions on any tag and on their state (`web/query.py`); the address holds the whole search, to bookmark it.

A cover's size is always its smaller side, the one that decides how sharp it shows. The embedded cover is measured from its header when a file is read into the metadata cache (`artwork` in the snapshot: format, width, height, bytes); a snapshot of an older cache version lacks it, and its cover's size counts as unknown until the file is read again. The album's `folder.jpg` is measured as the album list is built, its header alone, again only when its time or size changes (`library.folder_measure`). An album's size is that of its smallest cover, `folder.jpg` or embedded. A cover is small under `SMALL_COVER_BELOW` px (500 by default, `artwork.SMALL`, read once when `watch` starts): the **Cover under … px** filter and the cover review hold the albums with either one under it, and the overview counts those the review still asks about, an album answered staying small until the next tag update embeds its new `folder.jpg`, or for good once kept; and sorting by cover size puts the albums of unknown size last. An album's page gives both covers' size: its `folder.jpg` measured as the page opens, its embedded covers as the metadata cache holds them, so not the files the page reads (`library.album_covers`).

Six lists of albums to fix, each album opened from them keeping **Previous**, **Next** and the way back:

- **inconsistent albums**: tracks disagreeing on an album field (the genre included on a compilation), or a track without its disc number or number of discs, `1/1` for one disc, or without an album artist unless every track of the album is flagged compilation, since `organize` would otherwise file the tracks by their artist, splitting the album among several folders when their artists differ (`library.mixed_fields`);
- **years to fix**: a track without a year or with more than one (`dates.py`);
- **albums without a release type**: a track holding none, which Lyrion files among the albums; its type picked from the list, or taken from the album's editions;
- **repeated values**: a field holding a value twice, or values that differ;
- **feat. in the title**: a title naming a guest after a feat., whether the artist tag holds it or not (`split.rules.title_guests`), artist and title edited together, a button putting in the artist field the guests it lacks (`split.rules.guests_to_add`) and taking the feat. out of the title, for the album's preview; the track leaves the list once its title drops the feat., or once kept as it is from its album's page, a title at a time, written at once to `state/feat-kept.txt` by its artist and title (`split/guests.py`), until either changes;
- **tracks without lyrics** to review, neither instrumental nor awaited.

In every list, **Later** takes the place of **Next**: it sends the album to the end of the list, marked as put off there (`state/review-later.json`), and opens the next one. Once every album left in a list was put off, the list starts over in its own order, its marks gone (`reviews.Postponed.reset`); so do the reviews' questions and the orphans.

## Editing an album

The page reads the tracks from the files. Its fields, the tracks' and their lyrics are one form: **Preview the changes** shows what a `tag` pass would do, worked out at once; **Apply** queues it. A field left as shown is not rewritten, nor an album field whose tracks differ unless typed in. A struck-out gain removes every `REPLAYGAIN_*` tag of the track. A track's own album fields, opened from its row, are written to that track alone and take over the album's: the track is then filed in the folder they give it (`library.edits`).

- **Lyrics**: **Instrumental** writes `[Instrumental]`, which the tag update no longer looks up; **Look up online** asks `LYRICS_PROVIDERS` for one track. **Not available yet** is written at once to `state/lyrics-awaited.txt`: the track leaves the list but stays looked up.
- **Edition**: the release named by `DISCOGS_RELEASE_ID`, else the editions `EDITION_PROVIDERS` find by MBID, barcode, or album artist and album; a compilation without album artist is looked up as by Various Artists (`editions/`). Every provider is asked at once, their editions put together with their sources; one that says it is busy (429, 503) is asked up to three times more, after the wait it names or a doubling one (2, 4, 8 s); only the editions of the album's title are kept (edition suffixes aside, all of them when none is), one row per year and number of tracks (the countries, sources and genres of the editions it stands for put together; one of an unknown number of tracks joins the first of its year), and those of another number of tracks or without a year are folded away. **Take** puts a year in the form, or a genre: the provider's genre (Discogs' genre, not its styles; iTunes' primary genre; MusicBrainz' genres of the release its MBID names), turned into the validated one the genre list gives it, else as the provider spells it, which the genre review then asks about once applied. Or a release type, from MusicBrainz' release group (a live, soundtrack or remix release as such, else album, EP or single), Discogs' format descriptions (EP, Single, Album, LP) or iTunes' `- EP` and `- Single` suffixes, a compilation giving none, an edition without one taking the type the album's other editions give most (asked of the other providers for the Discogs release an album holds); taken in the spelling of the release type list, a type outside it shown but not taken.
- **Cover**: a click on it opens the album's page of the cover review, where `folder.jpg` alone is replaced, by a cover looked up online or a file sent (an image ffmpeg reads, 32 MB at most, converted to JPEG, never shrunk, taken whatever its size). The tags are only written by the form: its preview embeds `folder.jpg` into the tracks whose embedded cover differs, as the `tag` pass does once applied; the previous `folder.jpg` is kept in `state/covers/`, an image waits 7 days in `state/uploads/`.

## Renaming an artist

An artist's page counts its tracks by field and lists its albums. Its name is a form like an album's: **Preview the changes** shows the `tag` pass that rewrites the name in the album artist, artist and composer tags crediting it, within a list too, a tag of several values left alone (`artists.renamed`); **Apply** queues it and writes `OLD => NEW` to `state/artist-aliases.txt`, dropping a `!=` line keeping the two apart, so that the import and the tag update rename it too. A name whose alias would close a loop is refused before the preview.

## Reviews

One card per review, each with a switch (`state/reviews-off.json`), the repeated values and Lyrion's orphan play counts among them; the header's count on Reviews adds up what every review switched on has left. Every review opens on its list, from the overview as from this page: the albums of its work list, or the questions it asks in the order it asks them (`reviews.Postponed.order`), those put off last and marked; a row opens its album, or its question at its place (`?from=`, `common.question_list`). The credits, the artist spellings, the genres, the release types and the Discogs releases are asked one at a time, as `split --review` and `dedupe --review` ask them ([splitting.md](splitting.md), [dedupe.md](dedupe.md), [physical.md](physical.md)). An answer is written at once to `state/split-decisions.txt`, `state/artist-aliases.txt`, the genre list (`state/genres.txt`, which the first scan writes from the library's genres; until then the genre review waits), the release type list (`state/release-types.txt`, `releasetypes.DEFAULT` until the first answer writes it, a new type in lower case) or `state/physical.json`, and can be undone; **Later** moves a question to the end (`state/review-later.json`); a question answered or put off gives its place to the one now standing there, the first once past the end. **Apply the answers…** queues a dry run of the pass that applies them; the weekly tag update applies them too. These files, `state/lyrics-awaited.txt` and `state/feat-kept.txt` are also **edited** as text from their page (`web/editor.py`), `physical.json` as one line per answer ([physical.md](physical.md#on-the-dashboard)): each checked whole before it is written as typed, refused when it changed since it was opened, the version it replaces kept in `state/edits/` for one step back; a save builds the review's queue again, so that an answer taken out asks its question again. The text is also downloaded, and a file sent in its place (UTF-8) is put in the form with the lines it takes out and adds, saved only as the form is. A validated genre the text drops while tracks carry it is kept as a name of another genre, or let go back to the genre review, as the form is told.

The **small covers** review asks about the albums whose cover is small, the smallest first (`web/covers.py`). Nothing is looked up until asked, album by album: `editions/covers.py` asks MusicBrainz (the Cover Art Archive's front of the release group, MusicBrainz asked once a second at most), iTunes and Deezer at once, and keeps the largest image of a release whose artist and title match; how names are compared and which sizes are tried are its own. A candidate is shown only when its smaller side is above that of the album's largest cover, `folder.jpg` or embedded, which the next tag update puts in place anyway (`enrich/cover_files.py`); it is kept with the uploads (`state/uploads/`, seven days). Asking for another one looks up again with the releases already shown left out, so each source offers its next match. The albums kept are listed on their own page, each put back into the review from there (`/reviews/covers/kept`). An album's page opens the review on that album, whatever its cover's size, and an answer given there leads back to the album's page. Replacing it queues an applied `cover --no-embed` pass: `folder.jpg` alone, which the next tag update embeds where it differs. Like an answer, it is taken back from the page it leads to, without confirmation either: the pass withdrawn while it waits, else its journal undone, applied, and the album asked about again. That answer, and keeping the current cover, go to `state/cover-review.json` with the cover's size and whether it was kept, so the album comes back only once its cover changes to another size under the threshold.

## Adding music

- **Add from this computer**: only what the import takes, 2 GB a file, refused when the disk lacks room; written to a hidden `.upload-<id>` folder, then moved into the Inbox once complete (`web/uploads.py`).
- **Add from Deezer**: the `deezer` pass, applied at once, with an arl from the **Deezer settings** page or `DEEZER_ARL` ([deezer.md](deezer.md)). The manifest's `share_target` opens `/deezer/share` (`web/deezer.py`) from Android's share sheet: a GET only fills the form, which downloads once posted with the page's token.
- **Failed imports**: **Retry** moves an item of `_failed/` back to the Inbox, **Set aside** to `_done/`.

## Lyrion

With `LYRION_PERSIST_DB`, the orphan play counts of `persist.db`, opened read only. An answer goes to `playcount-matches.json`, never to `persist.db`, which only the `playcounts` pass writes. **Later** puts an orphan off to the end of those waiting, marked there (`state/review-later.json`), and opens the one now in its place. **Start a scan** asks Lyrion at once (`LYRION_URL`). The header shows a scan of Lyrion's only while `watch` follows it: one it asked for, from this page or after a pass (`LYRION_RESCAN`), until it ends or for `LYRION_SCAN_TIMEOUT` at most, or one a pass waits for. Lyrion is asked every `LYRION_SCAN_POLL` seconds by `Scan` (`integrations/lyrion.py`), never by a page, and not at all outside those scans. See [lyrion.md](lyrion.md).

## Access and security

No authentication: a trusted home network only, never the Internet; a VPN for remote access. Each form carries the page's token, and the dashboard answers only to an IP address, a name without a dot, a local suffix (`.local`, `.lan`, `.home`, `.home.arpa`, `.internal`) or a name of `MUSIC_LIBRARIAN_WEB_HOSTS`, against DNS rebinding (`web/security.py`). The Content Security Policy allows no inline script or style. It installs as an app over HTTPS or on `localhost` only.

Routes other programs use: `/health` (the compose healthcheck), `/manifest.webmanifest`, and `/deezer/ext/…` for the Chrome extension, 404 until its key is made, then only from its origin with `Authorization: Bearer <key>`.

## Code

`web/` holds one module per area: `app.py`, `security.py`, `history.py`, `albums.py`, `artists.py`, `library.py`, `query.py`, `reviews.py`, `editor.py`, `physical.py`, `covers.py`, `playcounts.py`, `uploads.py`, `deezer.py`, `passes.py`, `common.py`, `server.py` (waitress in a thread of `watch`), with `i18n/`, `templates/` and `static/`. The scripts are plain JavaScript, linted by eslint; the icons are symbols of `static/icons.svg`, always beside a label. Flask is only imported with `--listen`.
