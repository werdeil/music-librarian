# Dashboard

`watch --listen [HOST:]PORT` serves the dashboard while it watches the Inbox (port 8080 in the compose file, `WEB_PORT` in `.env` for the host's port; `MUSIC_LIBRARIAN_LISTEN` when `--listen` is not given; every interface without a host). It shows the library and what is left to fix in it, the passes running, queued and past with their output, and the questions the passes cannot settle alone; it edits an album's tags and adds music to the Inbox. Flask is only imported with `--listen`.

This page says what the dashboard lets one do and the rules a change to it must keep. What the pages look like is in `web/templates/` and `web/static/`, every string in `web/i18n/`.

## Rules

- **Nothing is applied without `watch --apply`.** Without it the dashboard is read-only (a badge says so): passes run as dry runs only, and every button that would change the library or the Inbox is disabled.
- **A dry run first.** Every pass is queued as a dry run; its run's page then offers to apply it, which queues the same command again, applied, planning anew from the library as it then is. An album's form shows its own preview before **Apply**, and the **Undo** its page offers is applied at once, itself undoable. Act at once, without a pass to preview: the Deezer download, an upload, a failed import retried or set aside, and the answers (reviews, awaited lyrics, Lyrion orphans).
- **The dashboard never runs a pass itself.** It queues a request; `watch` runs it between its own jobs, under the lock. A request that finds the lock taken (a command run by hand) is dropped and its page says so; a restart of `watch` drops the queue.
- **Every pass is journaled**, so it can be undone from its run's page (an undo is itself a dry run first) or with `undo`.
- **An edit carries what the page showed.** A track whose field changed in between, by a pass or another tagger, is refused (`REFUSED`) rather than overwritten.
- **Answers write files, not tags.** The reviews, the awaited lyrics and the Lyrion orphans write their answers at once to the state folder; a pass then applies them.
- **The network.** Outside an applied pass, only three lookups reach the network, each from an album's page or the Deezer settings and each writing nothing: one track's lyrics, an album's editions, and the arl checked with Deezer. The dashboard never asks Discogs for the collection: it reads the copy the last `physical` pass kept.
- **Pages never wait on the library.** The album list, the review queues and the Lyrion orphans are built in the background (`web/library.py`), as soon as `watch` starts serving and again whenever the metadata cache changes, one at a time, at most once a minute while a pass writes the cache and at once when it ends. Until a page's lists are built it shows a progress row, keeps the previous lists after a change, and reloads by itself once they are ready (`/built`), unless something was typed, ticked or unfolded on it.
- **Names.** The dashboard names each pass by a short name of its own (`commands` in `web/i18n/`: *Reorganization* for `organize`, *Tag update* for `enrich`, *Library read* for `scan`, *Discogs sync* for `physical`…), never by its command or flags; only a run's output stays as the command wrote it, in English.
- **Languages.** French or English after the browser's preferred language, English by default; every string lives in `web/i18n/fr.py` and `en.py`, with the same keys, which a test checks.

## The overview

Four cards, **Albums**, **Tracks**, **Genres** and **Artists**, each with its figures, a small chart, and a row per check with something left, which opens where it is fixed:

| Card | Checks |
|---|---|
| Albums | tracks without an embedded cover, inconsistent albums, years to fix, Discogs releases to match (once `physical` has read the collection) |
| Tracks | without ReplayGain (the pass dialog with only that box ticked), without lyrics to review, repeated values, Lyrion's orphan play counts |
| Genres | outside the validated list, tracks without genre |
| Artists | credits to split, artists to unify |

A card's corner counts its clean checks (`1/4`, `✓ 2/2`); a review switched off leaves that count and loses its row. The artists are counted as Lyrion lists them: album artist, artist and composer, cut on `;`. Above the cards, a row for the imports left in `_failed/` and one for a missing or refused Deezer arl. A library never scanned shows only a row to read it.

**Operations** holds **Add from this computer**, **Add from Deezer** (when set up) and **Run a pass**, then the schedule of `watch` (the Inbox read every 30 s and imported when it changed and once a day, the nightly reorganization, the weekly tag update and, with `--physical-at` and `DISCOGS_TOKEN`, the weekly Discogs sync) with each one's last run and next slot, and a link to the runs with problems of the last 7 days nobody has marked checked. The environment, folded at the bottom, gives the folders, the mode, Lyrion, the lyrics providers, the genre list and Deezer.

The header's pill, on every page while a pass runs or waits, opens onto the passes running (each can be stopped) and queued (each can be cancelled).

## Running a pass

**Run a pass** offers the import, the reorganization (`--since` ticked), the tag update (`--rescan`, and a box per step, unticking one passing its `--no-…`), the library read (`--force`) and, with `DISCOGS_TOKEN`, the Discogs sync; the credit split, the artist merge and the genres run from the Reviews page, and `playcounts` from the Lyrion page. A box that makes a pass long says so while it is in that state. The options ticked are kept in the run history (`OPTIONS` in `web/passes.py`).

A run's page follows the output live (new lines every 2 s), leads with the outcome once it ends, and offers **Apply this pass** for a dry run, **Undo this pass** for an applied pass that left a journal, and the way back to where it was started from. A pass can be stopped from its page or the pill: it ends the file it is on, as on `docker stop`, and `watch` goes on with its queue; a stopped scheduled pass runs again at its next slot. A pass started by hand in another container cannot be stopped from here. The `--review` modes of `split` and `dedupe` stay on the command line: their questions are the Reviews page.

## History and statuses

The history lists the queued requests first, then the 200 latest runs, filtered by pass or by the runs with problems nobody has marked checked. A run's page marks it checked; an import run can be marked only once the items it left in `_failed/` are retried or set aside, and is marked checked by the last of them. A pass started by `watch` says why: at startup, for new items in the Inbox, as the day's import (which purges `_done/`), or on its schedule. Times are the container's (`TZ`).

| Status | Meaning |
|---|---|
| Running | no end recorded, and its process is alive, or it ran in another container |
| OK | exit code 0 |
| To check | exit code 2: something was skipped, refused or failed; the output says what |
| Stopped | exit code 4, the rest done by the next pass |
| Failed | any other exit code, such as 5 for a failed Lyrion carry-over |
| Interrupted | it crashed or its process was killed, with no end recorded; `watch` marks its container's unfinished runs so when it starts |

A pass that found the lock taken is not kept. The output's lines are coloured by their tag (`web/history.py`).

## The library

The albums of the metadata cache, one per folder holding tracks, or their tracks (100 per page), searched by words without case or accents and sorted by artist, album, year or last change. **Advanced search** keeps the tracks by conditions on their fields, all or one of them: any tag by its name (an MP4 freeform or MP3 `TXXX` one included), the numbers, the lyrics, the awaited lyrics, the embedded cover, ReplayGain, a repeated value, the compilation flag, the physical mark and the format (`web/query.py`). The address holds the whole search (`?c=composer:empty&c=year:between:1990:1999&match=any&view=tracks`); the former `?only=<filter>` still opens its filter. The filters above the results are searches of their own (`PRESETS`). A file moved or deleted since it was cached is left out.

Four lists of albums to fix, each opening on its first album: **inconsistent albums** (the tracks disagree on an album field, a missing value counting as one, the genre aside on a compilation, or a track lacks its disc number or number of discs, which every album needs: `1/1` for one disc), **years to fix** (a track without a year, or with more than a year: see `dates.py`), **repeated values** (a field holding a value twice or several values that differ) and **tracks without lyrics** to review (neither instrumental nor marked awaited). An album opened from a list or a search keeps it: **Previous**, **Next** and the way back. In the list of tracks without lyrics, which loops, **Later** puts the album at the end, as the reviews' **Later** does.

## Editing an album

The album's page reads its tracks from the files themselves. Its fields, those of each track, their lyrics and its cover form one form: **Preview the changes** shows at once what a `tag` pass would do (worked out by the dashboard, writing nothing but the metadata cache), **Apply** queues it, which writes the tags and files the tracks again in one journal, and the page follows the pass until it ends. A field left as shown is not rewritten; an album field whose tracks differ shows its values, each highlighting its tracks, and stays alone unless typed in. The genre takes the validated list's spelling. A title or an album holding `;` is refused. Leaving the page with changes asks first.

The discs show when the album has several, a disc name or a track without its disc number; a disc's name is written to each of its tracks. A click on a track's gain strikes it out: applied, every `REPLAYGAIN_*` tag of the track goes, and the next tag update measures it again.

### Lyrics

A track's lyrics open under it, in the album's form, previewed and applied with it through `tag`, so **Undo** puts them back. **Instrumental** writes `[Instrumental]`, which keeps the tag update from looking the track up. **Look up online** asks `LYRICS_PROVIDERS` for that track at once, with the artist, title and album as typed, and puts what it finds in the box, writing nothing. **Not available yet, keep looking** is written at once to `state/lyrics-awaited.txt` (`ARTIST — TITLE — ALBUM — M:SS`), without a pass: the track leaves the list of tracks without lyrics, but every tag update still looks it up. The mark follows a move, compared without case or accents and within 3 s; it is lost when one of those four changes, and dropped once lyrics or the instrumental mark are written.

### Edition

**Look the edition up** shows the release the tracks name by their Discogs id (`DISCOGS_RELEASE_ID`), alone; otherwise it asks `EDITION_PROVIDERS` in turn (Discogs first once `DISCOGS_TOKEN` is set, MusicBrainz first otherwise, then iTunes in the store of `ITUNES_COUNTRY`), the first that finds some answering, by MBID or barcode, else by the album artist and album typed (`editions/`). A compilation without album artist, or of Various Artists, is looked up as by Various Artists on each provider, never by its first track's artist. **Take** puts an edition's year in the form; the year of an album is its edition's (see `dates.py`), and the tag update never looks an edition up.

### Cover

A click on the cover picks an image ffmpeg reads (32 MB at most), part of the form: previewed as JPEG with the sizes of the old and new covers, applied by the same `tag` pass, which writes `folder.jpg`, keeps the previous one in `state/covers/` and embeds the new one, as `cover` does. The image waits in `state/uploads/` for 7 days; after that, its preview can no longer be applied.

## Reviews

The Reviews page has a card per review: the credits holding several names, the artists spelled several ways, the genres outside the validated list, the Discogs releases to match, the tracks without lyrics, the inconsistent albums and the years to fix. Each can be switched off (`state/reviews-off.json`), which takes it out of the menu's count and of the overview; its answers still apply.

The questions are those of `split --review` and `dedupe --review` ([splitting.md](splitting.md), [dedupe.md](dedupe.md)), of the genres, and of the Discogs releases only close to an album or matching none ([physical.md](physical.md)), asked one at a time with the same suggestion. Each answer is written at once, as in the terminal, to `state/split-decisions.txt`, `state/artist-aliases.txt`, the genre list (`state/genres.txt` or `MUSIC_LIBRARIAN_GENRES`) or `state/physical.json`, and can be undone from the next page; an answer that settles questions further down skips them. **Later** moves a question to the end, after those never put off (`state/review-later.json`). Answers rewrite no tag: **Preview these answers** queues the pass that applies them, and the weekly tag update applies them too. Each review links to its file, shown read only; to change a line, edit the file.

## Adding music

**Add from this computer** sends folders and files into the Inbox, where `watch` imports them as any copy. Only what the import takes is sent (audio, images, `.pdf`, `.lrc`, `.cue`), 2 GB a file at most, refused at once when the disk lacks room for them all. The files land in a hidden `.upload-<id>` folder of the Inbox, which `watch` does not read, then each item moves into the Inbox once the last file has arrived (`Album (2)` when the name is taken); a cancel or a failure removes the folder, and one left by a closed tab goes after 24 hours (`web/uploads.py`).

**Add from Deezer** queues the `deezer` pass, applied at once, for an album or a playlist; it needs `DEEZER_PRE_KEY`, `DEEZER_IV` and an arl, given on the **Deezer settings** page (checked with Deezer, then kept in the state folder) or in `DEEZER_ARL`. That page also makes the key of the Chrome extension, whose routes are below. See [deezer.md](deezer.md).

**Failed imports** lists the items in `_failed/` with the reason their run gave: **Retry** moves one back to the Inbox's root, **Set aside** to `_done/`, at once and without a pass.

## Lyrion

Shown when `LYRION_PERSIST_DB` is set. It lists the orphan play counts `playcounts` finds in `persist.db`, opened read only: waiting for an answer, settled, or ignored. An orphan's page suggests the tracks whose path looks most like its own; **Give to this track**, **Ignore** and **Delete** write to `playcount-matches.json` at once, never to `persist.db`, which only the `playcounts` pass queued from the page writes. **Start a scan** asks Lyrion for its scan at once (`LYRION_URL`), whether `watch` applies its passes or not. See [lyrion.md](lyrion.md).

## Access and security

The dashboard has **no authentication**: it is meant for a trusted home network, and anyone reaching its port can see the library and run any pass. Never expose it to the Internet; for remote access, use a VPN such as WireGuard or Tailscale. Against other sites open in a browser of the network, each form carries the page's token (an upload in `X-CSRF-Token`), and against DNS rebinding the dashboard answers only to an IP address, a name without a dot, a name under `.local`, `.lan`, `.home`, `.home.arpa` or `.internal`, and those of `MUSIC_LIBRARIAN_WEB_HOSTS` (`--web-hosts`); any other name gets a 403 naming that setting (`web/security.py`). The Content Security Policy is `default-src 'self'; img-src 'self' blob:`: no inline script or style.

It installs as an app (Chrome or Edge's *Install app*, Safari's *Add to Home Screen*) only over HTTPS or on `localhost`, so on the home network behind a reverse proxy holding a certificate or `tailscale serve`, its name added to `MUSIC_LIBRARIAN_WEB_HOSTS`. It holds nothing offline.

## Routes other programs use

| Route | For |
|---|---|
| `/health` | `{"status": "ok", "version": …}`, the compose healthcheck |
| `/manifest.webmanifest` | the app manifest |
| `GET /deezer/ext/health`, `POST /deezer/ext/request`, `GET /deezer/ext/request/<id>` | the Chrome extension of `extensions/chrome`: 404 until its key is made, then only from a `chrome-extension://` origin with `Authorization: Bearer <key>`; they queue a download and say how far it got, each refusal a JSON `{"error": …}` |

Every other route serves the pages and their forms: see the `@app` routes of `web/`.

## Code

`web/` holds `app.py` (the overview, the pill, the manifest, the app put together), `security.py`, `history.py` (the history, a run's page and the forms that queue, apply, cancel or stop a pass), `albums.py` (the library's pages and forms), `library.py` (albums and tracks from the cache, searches, an album's fields and edits, the background builds), `query.py` (the advanced search), `reviews.py`, `physical.py` (the Discogs review), `playcounts.py` (the Lyrion pages), `uploads.py`, `deezer.py`, `passes.py` (the queue `watch` runs and how each command is built), `common.py`, `server.py` (waitress in a thread of `watch`, its request body raised to 2 GB), `i18n/`, `templates/` and `static/`.

- The scripts are plain JavaScript without framework or build, linted by `npx --yes eslint@9 src/music_librarian/web/static/*.js`.
- The icons are symbols of `static/icons.svg`, placed by the `icon` macro beside a label they never replace.
- Every response carries `Server-Timing`: `total`, and on an album's page `files`, `list` and `reviews`.
- Under 640 px the pages keep to the screen's width, the album's tracks and the schedule showing as cards.
