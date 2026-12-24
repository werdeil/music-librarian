"""The editions of an album looked up online, ranked for its page."""
import pytest

from music_librarian import editions
from music_librarian.editions.common import ProviderUnavailable


def edition(title="B", date="", tracks=2, exact=False, country=""):
    return {"title": title, "artist": "A", "date": date, "country": country, "label": "", "catalog": "",
            "barcode": "", "tracks": tracks, "format": "", "url": "u", "exact": exact}


def test_album_of():
    snaps = [{"tags": {"ALBUM ARTIST": ["A"], "album": ["B"], "barcode": [" 1234 "]}},
             None, {"tags": {"musicbrainz_albumid": ["r1"]}}]
    assert editions.album_of(snaps) == {"artist": "A", "title": "B", "mbid": "r1", "barcode": "1234",
                                        "tracks": 3, "discogs": "", "various": False}
    assert editions.album_of(snaps, {"artist": " C ", "title": ""})["artist"] == "C"


def test_a_compilation_is_of_various_artists():
    snaps = [{"tags": {"artist": ["A"], "album": ["Hits"], "compilation": ["1"]}},
             {"tags": {"artist": ["B"], "album": ["Hits"], "compilation": ["1"]}}]
    various = {"artist": "Various Artists", "various": True}
    assert editions.album_of(snaps).items() >= various.items()
    picked = lambda album: (album["artist"], album["various"])
    assert picked(editions.album_of(snaps, {"compilation": "0"})) == ("A", False)
    assert picked(editions.album_of(snaps, {"artist": "DJ C"})) == ("DJ C", False)
    assert editions.album_of(snaps[:1] + [{"tags": {"artist": ["B"]}}])["artist"] == "A"
    assert editions.album_of([{"tags": {"albumartist": ["Multi-interprètes"]}}]).items() >= various.items()


def test_ranked():
    album = {"title": "B", "tracks": 2}
    found = editions.ranked([edition(date="1990"), edition(date="2011-05-02", exact=True),
                             edition(title="Other", date="1980"), edition(tracks=3, date="1970"),
                             edition(date="")], album)
    assert [(e["year"], e["matches"]) for e in found] == [("2011", True), ("1990", True), ("", True),
                                                         ("1980", True), ("1970", False)]


@pytest.mark.parametrize("title", ["B", "B (Deluxe Edition)", "B - 50th Anniversary Edition", "The B",
                                   "B – Remastered 2011", "B [Live]"])
def test_bare_title_of_an_edition(title):
    assert editions.bare_title(title) == editions.bare_title("B")


def test_bare_title_keeps_a_dash_of_the_title():
    assert editions.bare_title("Live - Paris") != editions.bare_title("Live")


def test_narrowed_to_the_album_title():
    album = {"title": "B", "tracks": 2}
    found = [edition(title="B (Remastered)"), edition(title="Other"), edition(title="Other", exact=True)]
    assert [e["title"] for e in editions.narrowed(found, album)] == ["B (Remastered)", "Other"]
    assert editions.narrowed([edition(title="Other")], album) == [edition(title="Other")]


def test_one_row_per_year_and_number_of_tracks():
    found = editions.ranked([edition(date="1990", country="FR"), edition(date="1990-05", country="FR"),
                             dict(edition(date="1990", country="GB"), format="Vinyl", label="L"),
                             edition(date="1990", country="DE", tracks=None),
                             edition(date="1991", country="US", tracks=None),
                             edition(date="1990", country="FR", tracks=9)], {"title": "B", "tracks": 2})
    assert [(e["year"], e["country"], e["tracks"]) for e in editions.distinct(found)] == \
        [("1990", "FR, GB, DE", 2), ("1990", "FR", 9), ("1991", "US", None)]


def test_an_edition_found_by_two_providers_is_one_row_of_both():
    found = editions.distinct([dict(edition(date="1990", country="FR"), year="1990", sources=["musicbrainz"],
                                    genres=[]),
                               dict(edition(date="1990", country="GB"), year="1990", sources=["itunes"],
                                    genres=["Pop"], format="Digital", releasetype="single")])
    assert [(e["country"], e["sources"], e["genres"], e["releasetype"]) for e in found] == \
        [("FR, GB", ["musicbrainz", "itunes"], ["Pop"], "single")]


DOWN = ProviderUnavailable("down")


@pytest.mark.parametrize("brainz, store, expected", [
    ([edition(date="2011")], [], (["2011"], ("musicbrainz",), [])),
    ([edition(date="2011")], [edition(date="1990")], (["1990", "2011"], ("musicbrainz", "itunes"), [])),
    ([], [], ([], "none", [])),
    (DOWN, [], ([], "partly unavailable", ["musicbrainz"])),
    (DOWN, DOWN, ([], "unavailable", ["musicbrainz", "itunes"])),
    (DOWN, [edition(date="2011")], (["2011"], ("itunes",), ["musicbrainz"])),
])
def test_look_up(monkeypatch, brainz, store, expected):
    def provider(answer):
        def ask(_album):
            if isinstance(answer, Exception):
                raise answer
            return answer
        return ask
    monkeypatch.setenv("EDITION_PROVIDERS", "musicbrainz,itunes")
    monkeypatch.setitem(editions.PROVIDERS, "musicbrainz", provider(brainz))
    monkeypatch.setitem(editions.PROVIDERS, "itunes", provider(store))
    found, source, unreachable = editions.look_up({"artist": "A", "title": "B", "tracks": 1})
    assert ([e["year"] for e in found], source, unreachable) == expected


def test_nothing_to_look_up_with(monkeypatch):
    monkeypatch.setenv("EDITION_PROVIDERS", "nobody")
    assert editions.look_up({"artist": "A", "title": "", "tracks": 1}) == ([], "no metadata", [])
    assert editions.look_up({"artist": "A", "title": "B", "tracks": 1}) == ([], "none", [])


def test_a_release_without_type_takes_the_one_other_editions_give_most(monkeypatch):
    typed = lambda kind, title="B": dict(edition(date="2001", title=title), releasetype=kind)
    monkeypatch.setattr(editions, "PROVIDERS", {
        "discogs": lambda album: [dict(edition(date="1999", title="B"), releasetype="")],
        "musicbrainz": lambda album: [typed("ep"), typed("ep"), typed("single"), typed("album", "Other")]})
    monkeypatch.setenv("EDITION_PROVIDERS", "discogs,musicbrainz")
    found, _, _ = editions.look_up({"artist": "A", "title": "B", "tracks": 2})
    assert {e["year"]: e["releasetype"] for e in found} == {"1999": "ep", "2001": "ep"}

    held = edition(date="2009", exact=True)
    monkeypatch.setattr(editions.discogs, "release", lambda rid: held)
    found, source, _ = editions.look_up({"artist": "A", "title": "B", "tracks": 2, "discogs": "11"})
    assert source == editions.HELD and [e["releasetype"] for e in found] == ["ep", "ep"]


def test_an_album_holding_its_discogs_id_is_that_release_then_the_others(monkeypatch):
    asked = []
    held = dict(edition(date="2009", exact=True), releasetype="album")
    monkeypatch.setattr(editions.discogs, "release", lambda rid: asked.append(rid) or held)
    original = dict(edition(date="1975", exact=True), releasetype="album", url="u1")
    same_year = dict(edition(date="2009", country="GB"), releasetype="album", genres=["rock"],
                     url="u2")
    monkeypatch.setenv("EDITION_PROVIDERS", "discogs,musicbrainz,itunes")
    monkeypatch.setattr(editions, "PROVIDERS", {
        "discogs": lambda album: asked.append("search") or [],
        "musicbrainz": lambda album: [original, same_year], "itunes": lambda album: []})
    found, source, unreachable = editions.look_up({"artist": "A", "title": "B", "tracks": 2, "discogs": "11"})
    assert [(e["year"], e["country"], e["sources"]) for e in found] == [
        ("2009", "", ["discogs"]), ("1975", "", ["musicbrainz"]), ("2009", "GB", ["musicbrainz"])]
    assert (source, unreachable) == (editions.HELD, []) and asked == ["11"]

    def down(_rid):
        raise DOWN
    monkeypatch.setitem(editions.PROVIDERS, "itunes", down)
    found, source, unreachable = editions.look_up({"artist": "A", "title": "B", "tracks": 2, "discogs": "11"})
    assert len(found) == 3 and (source, unreachable) == (editions.HELD, ["itunes"])

    monkeypatch.setattr(editions, "PROVIDERS", {"musicbrainz": lambda album: []})
    monkeypatch.setattr(editions.discogs, "release", down)
    assert editions.look_up({"artist": "A", "title": "B", "tracks": 2, "discogs": "11"})[1] == "none"


def test_the_others_are_asked_under_the_discogs_name_too(monkeypatch):
    held = dict(edition(title="Costes 8", exact=True), artist="DJ C (2)", barcode="3 596971 0")
    asked = []

    def brainz(album):
        asked.append((album["artist"], album["title"], album["barcode"], album["various"]))
        if album["artist"] == "DJ C":
            return [dict(edition(title=album["title"], date="2005"), releasetype="album", url=album["title"])]
        return [edition(title="Other")]
    monkeypatch.setenv("EDITION_PROVIDERS", "musicbrainz")
    monkeypatch.setattr(editions, "PROVIDERS", {"musicbrainz": brainz})
    monkeypatch.setattr(editions.discogs, "release", lambda rid: held)
    found, _, _ = editions.look_up({"artist": "Various Artists", "title": "Costes, Volume 8", "barcode": "",
                                    "mbid": "", "various": True, "tracks": 2, "discogs": "11"})
    assert asked == [("Various Artists", "Costes, Volume 8", "", True),
                     ("DJ C", "Costes 8", "35969710", False),
                     ("DJ C", "Costes, Volume 8", "", False)]
    assert [(e["title"], e["releasetype"]) for e in found] == [("Costes 8", "album"),
                                                               ("Costes, Volume 8", "album")]


def of_type(kind, title="B", tracks=2, exact=False):
    return dict(edition(title=title, tracks=tracks, exact=exact), releasetype=kind)


@pytest.mark.parametrize("brainz, store, expected", [
    ([of_type("live")], [of_type("album")], ("live", "found")),   # iTunes' plain album comes last
    ([], [of_type("ep")], ("ep", "found")),
    ([of_type("single", tracks=5), of_type("ep", title="Other")], [], ("", "none")),   # not the album's own
    ([of_type("single", tracks=5, exact=True), of_type("ep")], [], ("single", "found")),   # its MBID first
    ([of_type("")], [], ("", "none")),
    (DOWN, [], ("", "musicbrainz (down)")),
])
def test_release_type_of(monkeypatch, brainz, store, expected):
    def provider(answer):
        def ask(_album):
            if isinstance(answer, Exception):
                raise answer
            return answer
        return ask
    monkeypatch.setenv("EDITION_PROVIDERS", "musicbrainz,itunes")
    monkeypatch.setitem(editions.PROVIDERS, "musicbrainz", provider(brainz))
    monkeypatch.setitem(editions.PROVIDERS, "itunes", provider(store))
    assert editions.release_type_of({"artist": "A", "title": "B", "tracks": 2}) == expected


def test_release_type_of_a_discogs_release_held(monkeypatch):
    monkeypatch.setattr(editions.discogs, "release", lambda rid: of_type("ep", exact=True))
    monkeypatch.setattr(editions, "PROVIDERS", {"musicbrainz": lambda album: pytest.fail("asked")})
    held = {"artist": "A", "title": "B", "tracks": 2, "discogs": "11"}
    assert editions.release_type_of(held) == ("ep", "found")
    assert editions.release_type_of({"artist": "A", "title": "", "tracks": 2}) == ("", "none")
