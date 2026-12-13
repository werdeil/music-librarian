# music-librarian

**English** · [Français](README.fr.md)

Keeps a music library filed the way Apple Music does, and imports new music into it from a drop folder. Made for ALAC `.m4a` libraries with some MP3, it runs as a single container that watches the drop folder, files what lands there, and enriches the tags with ReplayGain, cover art and lyrics. It can also split the composer and artist credits that hold several names into the `;`-separated form Lyrion understands, and unify the names of one artist spelled several ways.

Every command run by hand is a dry run unless `--apply` is passed, and every move is journaled so a run can be undone. `watch`, the container's process, applies the passes it runs, as the dashboard's own come after a dry run.

## What it does

- **`organize`** files the library as `Album Artist/Album/NN Title.ext` (falling back to the artist), `Compilations/Album/…` when the compilation flag is set, and `D-NN Title` for multi-disc albums. Characters Apple Music replaces (`/ : ? " | ’ ´ * < > \` …) become `_`. Accent normalization (NFC/NFD), case-only differences and truncated names are tolerated so existing files are not renamed for nothing, unless a folder spelled exactly as the target already exists next to the variant: the variant's files then join it. A new album joins the folder of such a variant in the same way (`AURORA` files into `Aurora/`). Side files (`folder.jpg`, booklets, `.lrc`) follow their album, renamed `folder (2).jpg` when the name is already taken there; `.DS_Store` and `._*` are deleted. An album whose tracks disagree on the compilation flag is reported as a conflict and left alone. A title or an album takes one value, without `;`: a track holding several, or a `;`, is skipped, so `import` sends its item to `_failed/`, and `tag` and the dashboard refuse to write one. Any other field holding values that differ (`Walk Off The Earth` and `Walk Off the Earth` as artist) is reported as `MULTIPLE`, and the pass then needs checking, but the track is filed by its first value. `.m4a` files whose index (`moov` atom) comes after the audio are rewritten with the index first, without re-encoding, so Lyrion streams them as `alc` instead of transcoding them as `alcx`. `--since` only rescans folders changed since the last full pass. The full rules are in [docs/naming-rules.md](docs/naming-rules.md).
- **`import`** takes album folders or loose files dropped in the Inbox (FLAC, ALAC, MP3), converts FLAC to ALAC with ffmpeg, one file per CPU at a time (tags and artwork kept, duration checked with ffprobe), files them all-or-nothing (a track holding several titles keeps the one its file is named after, `Voir voler un éléphant` of `Les Corbeaux; Voir voler un éléphant` in `14 - Voir voler un éléphant.flac`), and enriches only the target folders. Originals go to `_done/YYYY-MM-DD/` and are purged after 7 days; items that cannot be filed go to `_failed/`.
- **`enrich`** runs over the whole library and only fills what is missing or off: genres aligned with a validated list (see below), ReplayGain measured with ffmpeg, the covers aligned: each album's `folder.jpg` put in place from the best image at hand (a `cover.jpg` or `front.jpg` renamed, a PNG converted, the cover embedded in the tracks written out when larger by 10 px or more or when the folder has none; the `folder.jpg` replaced goes to the state folder, and every move is journaled, see [docs/architecture.md](docs/architecture.md)), then embedded into the tracks whose cover differs from it, a whole date cut down to the year of the edition owned, the only date kept (`--no-dates` to leave them: Lyrion shows the original year of an MP3 or a FLAC holding one, see [docs/architecture.md](docs/architecture.md)), the release types aligned with their list (see below), the tags other tools leave removed: MusicBrainz's and AcoustID's ids, iTunes' CD lookup, Sound Check and purchase, and the sort names (`--no-foreign` to leave them: Lyrion matches an artist and an album by their MusicBrainz id before their name, and pairs a sort name with a credit's names by position, see [docs/architecture.md](docs/architecture.md)), a value held twice in a field (`Copain de soupe; Copain de soupe`, or a composer named twice) kept once (`--no-repeats` to leave them), and lyrics from LRCLIB and NetEase, plus Musixmatch if enabled. Lyrics are only written when the provider's title, artist and duration match the file. Every track without lyrics is looked up on every pass, about 1.5 s each. A track a provider calls instrumental gets `[Instrumental]` as its lyrics, which keeps it from being looked up again; the dashboard marks one by hand from its album's page. A track whose lyrics no provider carries yet (a new release, a bootleg, a mashup) is marked awaited from its album's page, in `state/lyrics-awaited.txt`: it is still looked up on every pass, but leaves the dashboard's list of tracks without lyrics to sort out, until its artist, title, album or duration changes. A dry run looks nothing up nor measures anything: it shows the genre, cover file, cover, date, foreign tag, repeated value and credit changes, and counts the albums to search on iTunes, the tracks to measure and the tracks whose lyrics to look up, with the time the pass applied would take. `--no-lyrics` leaves the lyrics out, by far the slowest part, and `--no-genres`, `--no-replaygain` and `--no-covers` the other tools; such a pass does not stand in for the weekly one. With `--apply`, a `PROGRESS` line after each batch of 20 folders tells how far each tool has got and how long it has left, as one every 500 tags does for the steps that rewrite tags (dates, foreign tags, repeated values, credits), and each tool ends on one summary of its counts and the time it took.
- **`scan`** reads the metadata of the whole library into a cache in the state folder (`metadata.db`), then prints the track count per genre and the embedded covers by their smaller side (under 300, 300–499, 500–799, 800–999, 1000–1499, 1500 px and over); `scan --tags` also lists, format by format, the names of the tags the tracks hold (`TXXX:MusicBrainz Album Id`, `©nam`…) and how many tracks hold each, never their values. It first lists the library, then tells every 1,000 files read how many it has gone through out of the total, and the time left. `organize`, `enrich`, `import`, `split` and `dedupe` read the tags through that cache, so after one full read (about 20 minutes for 25,000 tracks on a hard disk) a pass only opens the files whose size or dates changed, and a dry run followed by `--apply` reads the library once. An applied pass reads the files it wrote back into the cache, and follows the files it moved there without reading them again, so the dashboard shows its changes without a scan. Files gone from the library are dropped from the cache by `scan` and by every complete `enrich` pass. `scan --force` reads every file again whatever the cache holds, as `enrich --rescan` does before enriching.
- **`split`** rewrites composer and artist tags such as `John Lennon/Paul McCartney` or `David Guetta feat. Sia` as `John Lennon; Paul McCartney` or `David Guetta; Sia`, the separator Lyrion splits on. A comma, a slash, an `&` or a `feat.` (`ft.`, `featuring`, any case) only splits a credit once decided: a credit that is an album artist somewhere (`AC/DC`, `Earth, Wind & Fire`) is kept, and any other one waits for a decision in `state/split-decisions.txt` (`split`, `keep`, or the names to write). `split --review` asks about those one at a time with a suggestion that Enter accepts, a known name such as `Iron & Wine` kept whole in it, and can stop and resume at any point. Album artists that look like a collaboration (`Iggy Pop, Muse` of known names, or a `feat.`) stay whole, but the dry run lists them as `GUARDED` and the review asks about them last, keeping them unless told to split, a `feat.` suggested split. An artist tag whose names hold the album artist but not first (`Big Pun; Fat Joe; Jennifer Lopez` on a Jennifer Lopez album) is asked about too, as `ORDER`, the album artist moved first suggested. The artist is only rewritten on tracks with an album artist or on those of a compilation. `import` runs it on what it files and `enrich` on the whole library; details in [docs/splitting.md](docs/splitting.md).
- **`dedupe`** finds the names of one artist spelled several ways: the same once case, accents, punctuation and a leading `The` are set aside (`Beyonce` / `Beyoncé`), the same MusicBrainz id, a close spelling (`Mettalica`), or a partial name (`Bach` / `Johann Sebastian Bach`). `dedupe --review` asks about each group one at a time and keeps the answers in `state/artist-aliases.txt` (`Beyonce => Beyoncé`, or `John Lennon != Julian Lennon`), and `--apply` rewrites the variants in the tags. `import` and `enrich` then apply the aliases by themselves. The dashboard renames an artist from its page, the artists' view of the library leading to it, and downloads that view as a text file with each name's counts; details in [docs/dedupe.md](docs/dedupe.md).
- **`watch`** is the container's long-running process, which applies every pass it runs (`--apply` is accepted and changes nothing): it imports whatever lands in the Inbox once the copy has settled (and runs the import once a day, at startup then each new day, to purge `_done/`), and can run `organize --since` nightly (`--organize-at`) and `enrich --rescan` weekly (`--enrich-at "sun 03:00"`), so the metadata cache is read again in full once a week, and `physical` weekly (`--physical-at`).
- **`tag PATH… --set FIELD=VALUE`** rewrites tag fields of tracks or of every track of a folder (title, artist, album artist, album, track and disc numbers and totals, disc name, grouping, year, genre, composer, compilation flag, release type (`album`, `ep`, `single`… as Lyrion groups an artist's releases), comment, Discogs release id; an empty value removes the field; `replaygain=`, which takes no value, removes the ReplayGain tags, measured again by the next `enrich`), then files them where their new tags put them, the tag changes and the moves in one journal. The dry run lists both; a genre takes the validated list's spelling. `tag PATH… --disc-names` copies the grouping, the only one of the two Apple Music shows, into the disc name Lyrion shows at the head of each disc, on the albums of several discs that each hold a grouping of their own (`Jupiter` and `Mars` on *Stadium Arcadium*), for the tracks without a disc name; the other albums with a grouping are listed as `KEPT`.
- **`cover FOLDER IMAGE`** puts an image as an album's `folder.jpg`, converted to JPEG with ffmpeg when in another format, the previous one kept in the state folder, then embeds it into the album's tracks, or with `--no-embed` leaves that to the next `enrich`. The dry run says what it replaces and how many tracks it would embed it into; `undo` puts the previous `folder.jpg` back.
- **`undo JOURNAL`** replays a run's journal in reverse, moves and tag changes alike.
- **The dashboard**, served by `watch --listen` (on port 8080 with the compose file), in English or French. Served over HTTPS, it installs as an app on a phone or a computer ([docs/web.md](docs/web.md#access-and-security)); details in [docs/web.md](docs/web.md).
  - **Passes**: those running and the recent ones, their output followed live, and the schedule; any command run as a dry run first, then applied, or an applied pass undone, from its page; a pass running stopped, or one still queued cancelled.
  - **Inbox**: folders or files added from the browser, imported by `watch` as any copy; the failed imports listed with their reason, each put back into the Inbox or set aside.
  - **Library**: its albums or tracks searched field by field (a field empty, filled or holding a value, a year between two others, the tracks without lyrics or embedded cover, a cover under 500 px…), the albums sorted by the size of their cover, the physical albums badged and filtered.
  - **An album's page**: its tags edited in a form, run as `tag`: its tracks' lyrics, each looked up online on demand or marked awaited; its year taken from the editions of the album MusicBrainz, Discogs or iTunes list on demand; its fields holding a value twice or several values marked; a track's ReplayGain deleted, or its `folder.jpg` embedded into its tracks. A click on the cover opens its page, to replace `folder.jpg` with an image in any format or one found online.
  - **Lists to work through**: the albums with a field holding a value twice or several values; those whose tracks disagree on an album field (album artist, year, number of discs…) or lack an album artist without being a compilation; those with a track without a year, or a year that is not alone; the tracks without lyrics left to sort out; the albums of the tracks whose title names a guest after a `feat.`, whether their artist tag holds it or not, to edit their artist and title album by album (a button moves the title's guests into the artist), or keep a track as it is.
  - **Reviews**, each opening on the list of what it asks, then one question per page: those of `split --review` and `dedupe --review`; the genres the validated list does not know; the release types their list does not know; the Discogs releases only close to an album, or matching none, to link each to its album; the albums whose cover is under 500 px, the smallest first, a sharper cover looked up on demand on MusicBrainz (the Cover Art Archive), iTunes and Deezer and shown beside it, to replace `folder.jpg` with (`cover --no-embed`, the next tag update embedding it) or keep the current one. The answers of the first four are edited as text too, or downloaded and sent back corrected.
- Optionally, for a [Lyrion Music Server](https://lyrion.org) (formerly Logitech Media Server) library, play counts and ratings follow moved files instead of being orphaned: the moves are carried over into its `persist.db`. The Alternative Play Count plugin must be installed, since its table is updated too (see [docs/lyrion.md](docs/lyrion.md)).
- **`deezer ID|URL…`** downloads albums (by their id or deezer.com address) and playlists (by their address), or either by its `link.deezer.com` short link, from Deezer into the Inbox, for `import` to file them as any drop: off until it is configured, for personal use with a paid account. A dry run reads the metadata only; with `--apply`, each album reaches the Inbox once complete, its unavailable tracks listed. The dashboard's Inbox, Android's share sheet (the dashboard installed as an app) and a Chrome extension ask for one too; see [Downloading from Deezer](#downloading-from-deezer) below.
- **`physical`** marks the albums owned on a physical medium, those of your Discogs collection, which is the one truth: `PHYSICAL` in the comment of each of their tracks, which a virtual library of Lyrion filters on, and the id of their release. A release added to the collection marks its album at the next pass, one taken out unmarks it; Discogs is only read. A release is the album holding its id, else the album of the same artist and title whatever the edition, a release of Various the compilation of its title; an album owned in several editions is each of them, physical while one is in the collection; an album only close to one is a question on the dashboard, its tags perhaps to correct. A dry run reads the collection only; see [Physical albums](#physical-albums) below.
- **`playcounts`**, with Lyrion too, gives the play counts and ratings left on files renamed outside a pass back to the tracks of the library: those a journal names at once, the others once picked with `--review` among the tracks whose path looks most like theirs. The history of a file deleted for good can be deleted instead. It also copies the plugin's plays to the tracks Lyrion counts none for, and Lyrion's to the tracks the plugin counts none for. The dashboard's **Lyrion** page lists these orphans, takes the answers and queues the pass.

## Running it

Docker is the intended way. ffmpeg comes with the image, and the build checks that it measures loudness there, so an image whose tools fail is never produced.

```bash
cp .env.example .env      # set the library, Inbox and (optionally) Lyrion paths
mkdir state               # journals, last run, lock, metadata cache and run history; must exist before the first start
docker compose build
docker compose up -d      # watch, organize nightly at 02:00, enrich on Sundays at 03:00, dashboard on :8080
journalctl -t music-librarian -f
```

Each pass also keeps its output in the state folder, wherever it was started from (`watch`, `docker compose run` or a shell): `state/runs/<id>.log`, with the 200 latest passes listed in `state/runs.db` (command, start and end, exit code, summary).

To use the published image instead of building it, replace the `build:` section and the `image:` line of `docker-compose.yml` with `image: ghcr.io/werdeil/music-librarian:0.1` (or `latest`), then `docker compose pull`. The `dev` tag follows `main` between releases, untested beyond the CI. Images are built for amd64 and arm64.

The library and the Inbox must sit under the single folder set in `MUSIC_LIBRARIAN_VOLUME`, mounted at the same path as on the host, so moves stay renames and journal paths are valid on both sides.

One-off runs, dry-run unless `--apply` is added:

```bash
docker compose run --rm music-librarian organize --since
docker compose run --rm music-librarian import
docker compose run --rm music-librarian enrich
docker compose run --rm music-librarian scan        # changes nothing in the library
docker compose run --rm music-librarian tag "/srv/music/Library/Beyonce/4" --set albumartist=Beyoncé
docker compose run --rm music-librarian split
docker compose run --rm music-librarian split --review   # interactive, writes the decisions only
docker compose run --rm music-librarian dedupe --review  # interactive, writes the aliases only
docker compose run --rm music-librarian physical         # reads the Discogs collection
docker compose run --rm music-librarian undo /state/journal/{date}.jsonl --apply
```

Without Docker: Python 3.12, ffmpeg on `PATH` and `pip install .` (`pip install -r requirements.txt .` for the tested versions), then `music-librarian {command} --help` (`music-librarian --version` for the version).

## Configuration

| Variable | Purpose |
|---|---|
| `MUSIC_LIBRARIAN_ROOT` | Library root (`--root`) |
| `MUSIC_LIBRARIAN_INBOX` | Drop folder, outside the library so a music server does not index it (`--inbox`) |
| `MUSIC_LIBRARIAN_STATE` | Journals, last run date, lock, metadata cache, run history, the credit split decisions, the artist aliases, the awaited lyrics, the guests kept in the title and the answers about the Discogs releases (`--state-dir`; `/state` in the image, `~/.local/state/music-librarian` otherwise) |
| `LYRION_PERSIST_DB`, `LYRION_MUSIC_ROOT` | Lyrion's `persist.db` and the library root as Lyrion sees it; history carry-over is off without them |
| `LYRION_URL` | Lyrion's address, e.g. `http://lyrion:9000` (`--lyrion-url`): an applied pass then waits for the end of Lyrion's scan before changing files of the library (not those an import brings from the Inbox) and before the carry-over; no waiting without it, nor with `--no-wait-scan` |
| `LYRION_USER`, `LYRION_PASSWORD` | Login, when Lyrion asks for one (`--lyrion-user`; the password is read from the environment only) |
| `LYRION_RESCAN` | `1` asks Lyrion for a scan once an applied pass moved or added tracks (`--lyrion-rescan`, needs `LYRION_URL`), so that Lyrion's AutoRescan plugin can be turned off; tags changed without a move wait for Lyrion's scheduled scan, see [docs/lyrion.md](docs/lyrion.md#asking-lyrion-for-a-scan) |
| `LYRION_SCAN_POLL`, `LYRION_SCAN_TIMEOUT` | Seconds between two looks at a scan (default `5`, `--scan-poll`) and seconds a scan is waited for (default `900`, `--scan-timeout`) |
| `LYRICS_PROVIDERS` | Lyrics providers tried in order (default `lrclib,netease`, see below; empty to look up no lyrics) |
| `MUSIXMATCH_TOKEN`, `LRCLIB_TIMEOUT` | Optional provider settings |
| `EDITION_PROVIDERS` | Providers of an album's editions, looked up from its page on the dashboard, all of them asked at once (default `musicbrainz,discogs,itunes`, `discogs,musicbrainz,itunes` once `DISCOGS_TOKEN` is set; empty to look up none) |
| `DISCOGS_TOKEN` | A Discogs personal access token (Settings, Developers, on discogs.com), for the edition lookup and for `physical`, which reads the collection of its owner: without one, Discogs is not asked |
| `ITUNES_COUNTRY` | The store the iTunes editions and covers are looked up in (default `us`) |
| `SMALL_COVER_BELOW` | The size in px, on its smaller side, under which the dashboard counts a cover as small, for its count, its filter and its review (default `500`) |
| `MUSIC_LIBRARIAN_LISTEN` | Address of the dashboard, `[HOST:]PORT` (`watch --listen`; the compose file sets `8080`, and `WEB_PORT` the host's port) |
| `DEEZER_PRE_KEY`, `DEEZER_IV` | The Deezer download's decryption key and IV, both needed for it, with an arl (see below) |
| `DEEZER_ARL` | The `arl` cookie of a logged-in Deezer session; optional, the dashboard's Deezer settings take one in its place |
| `MUSIC_LIBRARIAN_WEB_HOSTS` | Names the dashboard is reached by, comma-separated, besides an IP address, a name without a dot and the local suffixes `.local`, `.lan`, `.home`, `.home.arpa`, `.internal` (`watch --web-hosts`) |

The compose file reads its own variables from `.env`; `.env.example` documents them.

### Lyrics providers

[LRCLIB](https://lrclib.net) is an open database with a public API. NetEase Cloud Music and Musixmatch are reached through the endpoints of their own apps, which are not public APIs: they can change or block requests at any time, and using them may go against their terms of service. Musixmatch is therefore off by default; add it to `LYRICS_PROVIDERS` (e.g. `lrclib,musixmatch,netease`) if you accept that. Leave NetEase out the same way if you prefer.

### Genres

`import` and `enrich` rewrite each track's genre to the spelling of the validated genre list, `state/genres.txt`. The first scan of the whole library (`scan`, or the weekly `enrich`) writes it when there is none, each genre the library holds becoming a validated one, so nothing changes at first; until then genres are left alone. Each line is a validated genre, optionally followed by a colon and the names that stand for it (`Rap / Hip-hop / RnB: rap, hip hop`): to merge two spellings, move one after the colon of the other; to rename a validated genre, change its name and keep the old one after the colon, so its tracks are retagged rather than reported unknown. Names are compared without case, accents, spaces or punctuation, and a tag holding several genres (`Rock; Pop`) takes the first one the list knows. A genre the list does not know, imported or typed by hand, is left as is and reported as `UNKNOWN`: the dashboard's genre review asks whether to attach it to a validated genre or keep it as a new one, as it is, then `enrich` aligns it once its dry run is applied.

An album's genre can also be taken from its editions, on its page of the dashboard: the editions list shows the genre each provider gives (Discogs' genre, iTunes' primary genre, MusicBrainz' genres of the release its MBID names), and **Take** puts in the form the validated genre the list gives it, as for the year.

If `MUSIC_LIBRARIAN_GENRES` or `GENRE_LOOKUP` is still set, `watch` warns at start: neither is read any more, move a list kept elsewhere to `state/genres.txt`.

### Release types

Lyrion groups an artist's releases by their type (album, EP, single, live…), which `RELEASETYPE` holds, a free field. `enrich` rewrites it to the spelling of `state/release-types.txt`, in the format of the genre list (`ep: extended play`); without the file, the list is `album`, `ep`, `single`, `live`, `soundtrack` and `remix`, and the first answer of the dashboard's review writes it (`--no-releasetypes` to leave them). A type the list does not know is left as it is and reported as `UNKNOWN`: the dashboard's review asks whether to attach it to a validated type or add it to the list, in lower case. The list is closed: `tag`, the album page and the editions lookup give a type its spelling in the list, and one outside it is reported rather than taken. The albums whose tracks hold no type are listed on the dashboard, each opened on its page, its type picked from the list or taken from its editions.

### Physical albums

With `DISCOGS_TOKEN` set, `docker compose run --rm music-librarian physical --apply` writes `PHYSICAL` in the comment of the tracks of every album of your Discogs collection, and takes it out of the others'; the `watch` command of `docker-compose.yml` does it every Sunday at 04:00 (`--physical-at "sun 04:00"`), a slot left out without the token. In Lyrion, the [Virtual Library Creator](https://github.com/AF-1/lms-virtuallibrarycreator) plugin then makes a virtual library of them, with its Comment filter holding `PHYSICAL`. How releases are matched, the dashboard's pages and the plugin's settings are in [docs/physical.md](docs/physical.md).

### Downloading from Deezer

`deezer` is a Python rewrite of [deezer-music-download](https://github.com/werdeil/deezer-music-download), meant for personal use with a paid Deezer account: downloading may go against Deezer's terms of use, so it is off by default and no key comes with it. Set `DEEZER_PRE_KEY` and `DEEZER_IV` (the stream decryption's key and IV, to be found on your own), then give the `arl` cookie of your Deezer session on the dashboard (the overview's environment, Deezer, **settings**), which checks it with Deezer, or in `DEEZER_ARL`. The license token Deezer asks for is read from the arl, and read again once it expires. Then `docker compose run --rm music-librarian deezer <album id or address> --apply` drops the album into the Inbox. Where to find the values, the dashboard's dialog and settings, the Chrome extension of [`extensions/chrome`](extensions/chrome) and what its messages mean are in [docs/deezer.md](docs/deezer.md).

## Security

The dashboard has no authentication, by design: anyone who can reach its port sees the library's paths, the Inbox and the output of every pass, and can run any command on the library or add files to the Inbox, or download from Deezer when that is configured. Keep it on the home network: no port forwarding, no public reverse proxy. For remote access, join the network through a VPN such as WireGuard or Tailscale. Another website cannot reach it through a name of its own (DNS rebinding): the dashboard answers only to an IP address, a local name and the names of `MUSIC_LIBRARIAN_WEB_HOSTS`; details in [docs/web.md](docs/web.md#access-and-security).

## Documentation

- [Dashboard](docs/web.md): what it lets you do, the rules it keeps, and the statuses of a run
- [Naming rules](docs/naming-rules.md): how target paths are built, and when a file counts as in place
- [Splitting credits](docs/splitting.md): which composer and artist credits are split, and the decisions file
- [Unifying artist names](docs/dedupe.md): which names are grouped, and the aliases file
- [Lyrion history: carry-over and orphan play counts](docs/lyrion.md)
- [Downloading from Deezer](docs/deezer.md): configuration, command line, dashboard, Chrome extension and troubleshooting
- [Physical albums](docs/physical.md): the Discogs collection marked in the tags, how a release is matched, and the virtual library of Lyrion
- [Architecture](docs/architecture.md): the package layout and how each command runs, step by step

## Development

```bash
pip install -r requirements-dev.txt -e .
python -m pytest -q    # needs ffmpeg
pylint src tests
```

See [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request, and the [releases](https://github.com/werdeil/music-librarian/releases) for what changed between versions.

## License

[MIT](LICENSE)
