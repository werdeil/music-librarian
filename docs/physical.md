# Physical albums

`physical` marks the albums of the library you also own on a physical medium (CD, vinyl, cassette…): those of your [Discogs](https://www.discogs.com) collection, which is the one truth. A release added to the collection marks its album at the next pass, one taken out unmarks it; Discogs is only read, never written to. The mark is a word in the tracks' comment, so that a virtual library of Lyrion can gather them (see [In Lyrion](#in-lyrion)). The code is in [`physical/`](../src/music_librarian/physical).

## Setting it up

Create a personal access token on discogs.com (Settings, Developers, **Generate new token**) and set it in `DISCOGS_TOKEN`, the variable the edition lookup of the dashboard already reads. The collection is the one of the token's owner, every folder of it, whether the profile is public or not: no user name is needed.

```bash
docker compose run --rm music-librarian physical            # dry run
docker compose run --rm music-librarian physical --apply
```

The `watch` command of `docker-compose.yml` runs it every week with `--physical-at "sun 04:00"` (a day and a time, as `--enrich-at` takes them); without `DISCOGS_TOKEN`, the slot is left out (`SKIPPED  weekly physical` when `watch` starts) and the dashboard shows none. Like the weekly `enrich`, the slot is skipped when an applied pass already ran since (`state/physical_last_run`), and the first slot comes after the container starts, not at its start.

## What a physical album holds

- **`PHYSICAL` in the comment of its tracks**, as a word of its own: a comment already there is kept, the word added after it (`Signed copy PHYSICAL`) and taken out of it alone. The comment is the `©cmt` atom of an M4A, the `COMMENT` of a FLAC, the `COMM` frame without a description of an MP3 (iTunes' own `COMM` frames are left alone). The pass writes it into every track of a physical album and takes it out of every other album's, whoever wrote it there: to make an album physical, add its release to the collection.
- **The id of its release** (`DISCOGS_RELEASE_ID`, the name Mp3tag's Discogs source writes) in the tracks that hold none. A pass never removes it nor replaces it, since another tagger may have written it. `tag PATH --set discogs_release=…` sets it by hand.

## Which album a release is

Each release of the collection is matched to an album of the library (one album per folder, its album artist, else its artist, and its album title):

1. **by its id**: the album whose tracks hold the release's id;
2. **by its name**: the album of the same artist and title once case, accents, punctuation, `&` / `+` / `and`, a leading `The`, Discogs' numbers of homonyms (`Prince (2)`), a translated title after ` = ` and the brackets of an edition (`(Remastered 2009)`, `(Deluxe Edition)`, `(Bonus CD)`) are set aside: any edition of an album owned counts. A release of `Various` is the compilation of its title, whatever the album artist of its tracks;
3. **by an answer**: an album only close to a release is a question for the dashboard's review, answered "same album" or "another album". It is close when one of the artist or the title is the same and the other similar (`OK Computer` and `OK Computer OKNOTOK 1997 2017`), when both are the same but for spaces or letters such as `ø` (`Mambopunk` and `Mambo Punk`, `Love Live` and `Løve Live`), which may be a spelling to correct in the tags, or when only a bracket naming another record tells them apart (`(Remix)`, `[Live]`, `(Acoustic)`, `EP`…: `Origin of Symmetry (XX Anniversary RemiXX)` is not `Origin of Symmetry`). Until it is answered, the album is left as it is, marked or not.
4. **by a link**: a release no album matches, none close to it or every close one answered "another album", is a question of the dashboard too, which searches the library for the album it is (see [On the dashboard](#on-the-dashboard)). The album linked is matched as by its id, which the pass then writes in its tracks.

A release several albums match marks each of them (an album and its deluxe edition, both in the library), and an album is any number of releases, its editions owned (a CD and a vinyl): each is matched to it by any of the four ways, even once another edition is, and it stays physical while one of them is in the collection. Its tracks hold the id of the first, the one its output names.

A collection Discogs answers empty unmarks nothing (`WARNING  empty collection`), in case it answered wrong, and an album under question is left as it is until answered.

## The output

```
DISCOGS  collection of me: 412 releases
PHYSICAL Air/Moon Safari
         ← Discogs 11: Air – Moon Safari (Vinyl, 1998)
UNMARK   Björk/Post  (not in the Discogs collection)
DISCOGS  Daft Punk/Discovery  ← release 9 (12 tracks)
REVIEW   Radiohead/OK Computer OKNOTOK
         ~ Discogs 22: Radiohead – OK Computer (CD, 1997)
ABSENT   Discogs 33: Daft Punk – Homework (CD, 1997)
```

`PHYSICAL` is an album to mark, with the release that makes it physical and, in brackets, how it was matched when it is not the name; `UNMARK` one to unmark; `DISCOGS` an album already marked whose tracks are to hold the id; `REVIEW` a release only close to an album, a question of the dashboard; `ABSENT` a release no album of the library is, until it is linked to one. The summary counts each of them.

The dry run reads the collection and changes nothing in the library; it keeps the collection read in `state/physical-collection.json`, which the dashboard reads instead of asking Discogs. Every tag written goes through the journal: `music-librarian undo` restores it.

Exit codes: 0 = OK, 2 = collection unreadable (no token, a token refused, Discogs out of reach), unreadable files or failed writes, 3 = another pass is running, 4 = stopped before the end.

## On the dashboard

- **The library** badges the cover of the albums whose every track holds `PHYSICAL` (a round disc in its top right corner, **Physical** on hover), and its **Physical** filter keeps them; the advanced search tests it as **Physical**, under State.
- **An album's page** shows the same disc on its cover when every track holds the word, darkened when only some do, how many on hover. **Look the edition up** shows the release its tracks name on Discogs, then the editions the other providers have of it; for an album without one, it lists the editions Discogs has of it (first, with a token), each linking its page, to add it to the collection.
- **Reviews** asks about the releases only close to an album, one page at a time: **Same album**, which the next pass marks, or **Another album**, never asked again. Then about the releases no album matches: the albums whose artist, title or folder hold the words searched, an album already physical through another edition badged **Physical**, as in the question about a close one, the release's title at first, or whose title is like them, to pick one and **Link to this album**, which the next pass marks; or **Not in the library**, never asked again. Each answer is kept in `state/physical.json`; the review's button queues the pass. The answers are listed, and edited as text, from the card's **Answers**: one line per answer, `RELEASE = ARTIST — TITLE` (same album), `RELEASE != ARTIST — TITLE` (another album), `RELEASE -> FOLDER` (linked) or `RELEASE ->` (not in the library), the artist and title as compared, each release named in a comment from the collection kept; a folder not in the library is refused.

The dashboard reads the collection the last pass kept, and never asks Discogs for it.

## In Lyrion

The [Virtual Library Creator](https://github.com/AF-1/lms-virtuallibrarycreator) plugin builds a virtual library out of the tracks whose comment holds `PHYSICAL`:

1. Install Virtual Library Creator from Lyrion's plugins (Settings, Manage Plugins).
2. In its settings, create a virtual library with the **Comment** filter, the comment holding `PHYSICAL`, and a name (`Physical`).
3. Pick that library in Lyrion's library selector (Material Skin, or the web interface).

A virtual library is a list of tracks: an album shows whole in it when each of its tracks holds the word, which is what `physical` writes. Lyrion reads a comment changed without a move on its next scan of changed files: run one (Settings, Rescan, **Look for new and changed media files**), or wait for its scheduled one; see [lyrion.md](lyrion.md#asking-lyrion-for-a-scan).
