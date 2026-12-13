"""
foreign — the tags other tools leave, that the library does without.

MusicBrainz's ids (MusicBrainz Album Id, MUSICBRAINZ_ALBUMID, UFID:http://musicbrainz.org…),
AcoustID's and MusicIP's, iTunes' CD lookup, Sound Check and encoding (iTunes_CDDB_1, iTunNORM,
Encoding Params…), the MP4 atoms of an iTunes purchase (apID, ownr, purd, cnID…) and the sort
names (soar, TSOP, ARTISTSORT…), as tags.is_foreign() names them. Lyrion matches an artist and an
album by their MusicBrainz id before their name, so a stray or wrong id splits or merges them, and
pairs a sort name with a credit's names by position, so one a split or an alias left behind
sorts the artist wrongly.

enrich runs it after dates, and import on the folders it files (--no-foreign on enrich to leave
them). Which tracks hold one is read from the tag names of the metadata cache, so a dry run opens
no file; the log shows one line per album folder.

Every tag change goes through the journal: `music-librarian undo` writes the tags back.
"""
from collections import defaultdict

from music_librarian import repeats
from music_librarian.core.files import relative
from music_librarian.core.log import count
from music_librarian.media import fields, tags


def plan(scan, root, state_dir, log, stats):
    """[(path, FOREIGN, None, [])] of the tracks under `scan` holding a foreign tag, through the metadata
    cache, the tags removed to be read from the file (credit_tags.rewrite_tags)."""
    writes, folders = [], defaultdict(lambda: [0, set()])
    for p, _snap, cache in repeats.cached(scan, root, state_dir, log, stats):
        names = [n for n in cache.tag_names(p) or () if tags.is_foreign(n)]
        if names:
            writes.append((p, fields.FOREIGN, None, []))
            folder = folders[p.parent]
            folder[0] += 1
            folder[1].update(tags.bare_name(n) for n in names)
            stats["tracks to clean"] += 1
            stats["tags to remove"] += len(names)
    for folder, (n, names) in sorted(folders.items()):
        shown = ", ".join(sorted(names, key=str.lower))
        log(f"FOREIGN  {count(n, 'track')}: {shown}  {relative(folder, root)}")
    return writes


def foreign_pass(opts, log):
    """A foreign tags pass over `opts` (a split.library.CreditOptions), as repeats.tag_pass runs it."""
    return repeats.tag_pass(opts, log, "foreign tags", plan,
                            ("Foreign tags", ("scanned", "tracks to clean", "tags to remove", "rewritten",
                                              "skipped", "errors")))
