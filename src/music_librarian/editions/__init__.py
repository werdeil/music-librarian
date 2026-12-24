"""The editions of an album looked up online, by hand from its page only: every provider of
`EDITION_PROVIDERS` asked at once, their editions put together. Nothing is written."""
import logging
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from music_librarian.editions import discogs, itunes, musicbrainz
from music_librarian.editions.common import VARIOUS_ARTISTS, ProviderUnavailable, is_various
from music_librarian.lyrics.matching import fold_name

log = logging.getLogger(__name__)

# A provider takes the album ({"artist", "title", "mbid", "barcode", "various"}) and returns its editions:
# {"title", "artist", "date", "country", "label", "catalog", "barcode", "tracks", "format", "genres",
# "releasetype", "url", "exact"}, exact when the album's MBID or barcode named it, genres as the provider
# names them.
PROVIDERS = {"musicbrainz": musicbrainz.fetch, "discogs": discogs.fetch, "itunes": itunes.fetch}
NAMES = {"musicbrainz": "MusicBrainz", "discogs": "Discogs", "itunes": "iTunes"}
HELD = "held"   # the source of the release an album's tracks name by their Discogs id
DEFAULT_PROVIDER_ORDER = "musicbrainz,discogs,itunes"
WITH_DISCOGS_TOKEN = "discogs,musicbrainz,itunes"
# a release's own suffix after a dash: "Abbey Road - 50th Anniversary Edition", "Hits – Remastered"
_EDITION_SUFFIX = re.compile(r"\s+[-–—:]\s+[^-–—:]*\b(deluxe|remaster(ed)?|expanded|edition|anniversary|"
                             r"bonus|version|reissue|ep|single)\b[^-–—:]*$", re.IGNORECASE)


def enabled_providers():
    """The ordered provider list of `EDITION_PROVIDERS`, by default Discogs first once it has a
    token; unknown names are ignored."""
    raw = os.getenv("EDITION_PROVIDERS", WITH_DISCOGS_TOKEN if discogs.token() else DEFAULT_PROVIDER_ORDER)
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    return [(n, PROVIDERS[n]) for n in names if n in PROVIDERS]


def album_of(snapshots, typed=None):
    """The album the metadata cache snapshots of its tracks describe, as the providers take it, with
    the artist and title of `typed` where they are not blank, plus "tracks", its number of tracks, and
    "various", true for a compilation of no album artist or of Various Artists, its artist then that.
    `typed` "compilation", "1" or "0", stands for the tracks' compilation flag."""
    typed = typed or {}
    tags = [{k.lower(): v for k, v in snap.get("tags", {}).items()} for snap in snapshots if snap]

    def first(*keys):
        return next((v.strip() for easy in tags for k in keys for v in easy.get(k, []) if v.strip()), "")
    compilation = typed.get("compilation") if typed.get("compilation") in ("1", "0") else \
        "1" if tags and all((easy.get("compilation") or [""])[0] == "1" for easy in tags) else "0"
    album_artist = first("albumartist", "album artist")
    album = {"artist": album_artist or ("" if compilation == "1" else first("artist")),
             "title": first("album"), "mbid": first("musicbrainz_albumid"), "barcode": first("barcode"),
             "tracks": len(snapshots), "discogs": first("discogs_release_id")}
    album.update({k: typed[k].strip() for k in ("artist", "title") if (typed.get(k) or "").strip()})
    album["various"] = is_various(album["artist"]) or (compilation == "1" and not album["artist"])
    if album["various"]:
        album["artist"] = VARIOUS_ARTISTS
    return album


def bare_title(title):
    """A release title as compared with the album's: folded, its edition suffix and notes dropped."""
    return fold_name(_EDITION_SUFFIX.sub("", title or ""))


def narrowed(editions, album):
    """The editions named exactly, and those of the album's very title once bare; all of them when that
    leaves none."""
    title = bare_title(album.get("title"))
    kept = [e for e in editions if e["exact"] or bare_title(e["title"]) == title]
    return kept or editions


def _joined(kept, e):
    kept["exact"] = kept["exact"] or e["exact"]
    countries = [c for c in (kept["country"].split(", ") + [e["country"]]) if c]
    kept["country"] = ", ".join(dict.fromkeys(countries))
    for field in ("sources", "genres"):
        kept[field] = list(dict.fromkeys(kept[field] + list(e.get(field, []))))
    kept["releasetype"] = kept.get("releasetype") or e.get("releasetype", "")


def distinct(editions):
    """The editions in order, one per year and number of tracks: each later one of the same is joined
    to the first, its country, sources and genres added, and one of an unknown number of tracks to the
    first of its year."""
    rows, of_year = {}, {}
    for e in editions:
        k = (e["year"], e["tracks"])
        kept = rows.get(k) or (of_year.get(e["year"]) if e["tracks"] is None else None)
        if kept is None:
            rows[k] = dict(e, sources=list(e.get("sources", [])), genres=list(e.get("genres", [])))
            of_year.setdefault(e["year"], rows[k])
        else:
            _joined(kept, e)
    return list(rows.values())


def ranked(editions, album):
    """The editions, those the album's MBID or barcode named first, then those of its number of tracks,
    then those of its very title, each kind the earliest first; each with "year" and "matches"."""
    title = fold_name(album.get("title"))
    out = [dict(e, year=e["date"][:4] if e["date"][:4].isdigit() else "",
                matches=e["tracks"] == album["tracks"]) for e in editions]
    return sorted(out, key=lambda e: (not e["exact"], not e["matches"], fold_name(e["title"]) != title,
                                      not e["year"], e["date"]))


def look_up(album):
    """(the editions of `album` of its title, ranked, repeats left out, each with its "sources"; the
    names of the providers that found some, in order, or why none did: "no metadata", "none" when
    every provider answered without any, "partly unavailable" when the others did, or "unavailable";
    the names of the providers that did not answer, in order). An album holding its Discogs release
    id is that release first, never joined, then the other providers' editions, under its name too, the
    source HELD, while Discogs answers. An edition without a release type takes
    the one the album's other editions give most, those of the other providers for a release held."""
    if album.get("discogs") and album["discogs"].isdigit():
        try:
            held = discogs.release(album["discogs"])
        except ProviderUnavailable as exc:
            log.warning("editions: discogs unreachable (%s)", exc)
            held = None
        if held:
            kept, silent = _beside(held, album)
            held = dict(held, sources=["discogs"], releasetype=held.get("releasetype") or common_type(kept))
            return ranked([held], album) + _listed(kept, album), HELD, silent
    if not (album.get("mbid") or album.get("barcode") or (album.get("artist") and album.get("title"))):
        return [], "no metadata", []
    providers = enabled_providers()
    if not providers:
        return [], "none", []
    found, named, _ = _found(providers, album)
    unreachable = [name for name, editions in named if editions is None]
    if found:
        answered = tuple(name for name, editions in named if editions)
        return _listed(narrowed(found, album), album), answered, unreachable
    if not unreachable:
        return [], "none", []
    return [], "unavailable" if len(unreachable) == len(providers) else "partly unavailable", unreachable


def release_type_of(album):
    """The release type a pass may write on `album` without asking: (the type, "" when none can be vouched
    for; "found", "none", or, when a provider did not answer and none was found, which and why:
    "musicbrainz (HTTP 503)"). Only the
    editions its Discogs id, MBID or barcode names count, else those of its very title and number of
    tracks; MusicBrainz' and Discogs' types come before iTunes', which calls any release without suffix an
    album."""
    if (album.get("discogs") or "").isdigit():
        try:
            held = discogs.release(album["discogs"])
        except ProviderUnavailable as exc:
            log.warning("editions: discogs unreachable (%s)", exc)
            held = None
        if held and held.get("releasetype"):
            return held["releasetype"], "found"
    providers = enabled_providers()
    named_by = album.get("mbid") or album.get("barcode") or (album.get("artist") and album.get("title"))
    if not providers or not named_by:
        return "", "none"
    found, _, failed = _found(providers, album)
    title = bare_title(album.get("title"))
    kept = [e for e in found if e["exact"]] or [
        e for e in found if e["tracks"] == album["tracks"] and bare_title(e["title"]) == title]
    kind = common_type([e for e in kept if e["sources"] != ["itunes"]]) or common_type(kept)
    if kind:
        return kind, "found"
    return "", ", ".join(f"{name} ({why})" for name, why in failed) or "none"


def _found(providers, album):
    """(the editions `providers` [(name, provider)] give of `album`, each with its "sources"; [(name,
    its editions, None when it did not answer)]; [(name, why)] of those that did not), every provider
    asked at once."""
    if not providers:
        return [], [], []
    with ThreadPoolExecutor(len(providers)) as pool:
        answers = list(pool.map(lambda named: _ask(*named, album), providers))
    named = [(name, editions) for (name, _), (editions, _) in zip(providers, answers)]
    failed = [(name, why) for (name, _), (_, why) in zip(providers, answers) if why]
    return [dict(e, sources=[name]) for name, editions in named for e in editions or []], named, failed


def common_type(editions):
    """The release type the most `editions` give, "" when none gives one."""
    kinds = Counter(e["releasetype"] for e in editions if e.get("releasetype"))
    return kinds.most_common(1)[0][0] if kinds else ""


def _names_of(held, album):
    """`album` as its Discogs release `held` names it, barcode included, then under its own title."""
    artist = re.sub(r"\s+\(\d+\)(?= & |$)", "", held.get("artist") or "")   # Discogs numbers homonyms
    various = is_various(artist)
    named = dict(album, artist=VARIOUS_ARTISTS if various else artist, mbid="", barcode="", various=various)
    return [dict(named, title=held.get("title") or "", barcode=re.sub(r"\D", "", held.get("barcode") or "")),
            named]


def _beside(held, album):
    """(What the providers other than Discogs find of `album`, by its own tags and by its Discogs release
    `held`, of either title, or all of it when none is; the names of those that did not answer)."""
    providers = [(n, p) for n, p in enabled_providers() if n != "discogs"]
    asked = []
    for named in [album] + _names_of(held, album):
        names = [(a.get("artist"), a.get("title")) for a in asked]
        if named.get("barcode") or (named.get("artist"), named.get("title")) not in names:
            asked.append(named)
    answers = [_found(providers, a) for a in asked]
    found = {}
    for e in (e for editions, _, _ in answers for e in editions):
        if e["url"] not in found or e["exact"]:
            found[e["url"]] = e
    titles = {bare_title(a["title"]) for a in asked if a.get("title")}
    kept = [e for e in found.values() if e["exact"] or bare_title(e["title"]) in titles]
    silent = {name for _, named, _ in answers for name, editions in named if editions is None}
    return kept or list(found.values()), [n for n, _ in providers if n in silent]


def _listed(editions, album):
    kind = common_type(editions)
    return [dict(e, releasetype=e.get("releasetype") or kind) for e in distinct(ranked(editions, album))]


def _ask(name, provider, album):
    """(The provider's editions of `album`, None when it does not answer; why it did not, else "")."""
    try:
        return provider(album), ""
    except ProviderUnavailable as exc:
        log.warning("editions: %s unreachable (%s)", name, exc)
        return None, str(exc)
