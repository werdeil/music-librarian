"""Discogs and iTunes as edition providers, on recorded answers."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest
import requests

from music_librarian import editions
from music_librarian.editions import discogs, itunes


class Answer:
    def __init__(self, status, payload):
        self.status_code, self.payload = status, payload

    def json(self):
        return self.payload


@pytest.fixture
def web(monkeypatch):
    """The requests asked, each answered by the first of `answers` ({url part: payload}) that matches."""
    asked, answers = [], {}

    def get(url, params=None, headers=None, **_kwargs):
        asked.append((url, params, headers))
        for part, payload in answers.items():
            if part in url:
                return payload if isinstance(payload, Answer) else Answer(200, payload)
        return Answer(404, {})
    monkeypatch.setattr(requests, "get", get)
    for module in (discogs, itunes):
        monkeypatch.setattr(module, "INTERVAL", 0)
    return asked, answers


ALBUM = {"artist": "Arctic Monkeys", "title": "The Car", "mbid": "", "barcode": "", "tracks": 10}
ITUNES = {"collectionType": "Album", "collectionName": "The Car", "artistName": "Arctic Monkeys",
          "releaseDate": "2022-10-21T07:00:00Z", "country": "FRA", "copyright": "℗ 2022 Domino",
          "trackCount": 10, "collectionViewUrl": "https://music.apple.com/fr/album/1",
          "primaryGenreName": "Alternative"}


def test_itunes(web, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("ITUNES_COUNTRY", "FR")
    near = [{**ITUNES, "collectionName": "The Car (Deluxe Edition)", "collectionViewUrl": "deluxe"},
            {**ITUNES, "collectionName": "The Car - EP", "collectionViewUrl": "ep"},
            {**ITUNES, "collectionName": "AM", "collectionViewUrl": "other album"},
            {**ITUNES, "artistName": "The Cars", "collectionViewUrl": "other artist"},
            {**ITUNES, "collectionName": "Cars", "artistName": "Pixar", "collectionViewUrl": "film"}]
    answers["/search"] = {"results": [ITUNES, {"collectionType": "Compilation"}]}
    found = itunes.fetch(ALBUM)
    assert found == [{"title": "The Car", "artist": "Arctic Monkeys", "date": "2022-10-21", "country": "FR",
                      "label": "℗ 2022 Domino", "catalog": "", "barcode": "", "tracks": 10,
                      "format": "Digital", "genres": ["Alternative"], "releasetype": "album",
                      "url": "https://music.apple.com/fr/album/1", "exact": False}]
    assert asked[0][1]["term"] == "Arctic Monkeys The Car" and asked[0][1]["country"] == "fr"
    answers["/search"] = {"results": [ITUNES, *near]}
    assert [e["url"] for e in itunes.fetch(ALBUM)] == ["https://music.apple.com/fr/album/1", "deluxe", "ep"]
    answers["/lookup"] = {"results": [ITUNES]}
    assert itunes.fetch({**ALBUM, "barcode": "123"})[0]["exact"]


COMPILATION = {"artist": "Various Artists", "title": "Hits", "mbid": "", "barcode": "", "tracks": 20,
               "various": True}


def test_itunes_compilation(web, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("ITUNES_COUNTRY", "FR")
    answers["/search"] = {"results": [
        {**ITUNES, "collectionType": "Compilation", "collectionName": "Hits",
         "artistName": "Multi-interprètes", "collectionViewUrl": "various"},
        {**ITUNES, "collectionName": "Hits", "collectionViewUrl": "an artist's"}]}
    assert [e["url"] for e in itunes.fetch(COMPILATION)] == ["various"]
    assert asked[0][1]["term"] == "Hits"


def test_discogs_compilation(web, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    answers["database/search"] = {"results": [{"title": "Various - Hits", "uri": "/release/1"},
                                              {"title": "Someone - Hits", "uri": "/release/2"}]}
    assert [e["url"] for e in discogs.fetch(COMPILATION)] == ["https://www.discogs.com/release/1"]
    assert asked[0][1] == {"release_title": "Hits", "type": "release", "per_page": 50}


def test_discogs(web, monkeypatch):
    asked, answers = web
    assert discogs.fetch(ALBUM) == [] and not asked                      # without a token
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    answers["database/search"] = {"results": [
        {"title": "Arctic Monkeys - The Car", "year": "2022", "country": "UK", "label": ["Domino", "Domino"],
         "catno": "WIGLP499", "format": ["Vinyl", "LP"], "barcode": ["887828"], "uri": "/release/1-The-Car",
         "genre": ["Rock"], "style": ["Indie Rock"]}]}
    [found] = discogs.fetch(ALBUM)
    assert (found["title"], found["artist"], found["date"], found["label"], found["catalog"],
            found["format"], found["url"], found["genres"], found["releasetype"]) == \
        ("The Car", "Arctic Monkeys", "2022", "Domino", "WIGLP499", "Vinyl; LP",
         "https://www.discogs.com/release/1-The-Car", ["Rock"], "album")
    assert asked[0][2]["Authorization"] == "Discogs token=t0k"
    assert asked[0][1] == {"artist": "Arctic Monkeys", "release_title": "The Car", "type": "release",
                           "per_page": 50}


@pytest.mark.parametrize("words, kind", [
    (["CD", "Album"], "album"), (["Vinyl", "7\"", "Single"], "single"), (["CD", "Maxi-Single"], "single"),
    (["CD", "EP"], "ep"), (["CD", "Compilation"], ""), ([], ""),
])
def test_discogs_release_type(words, kind):
    assert discogs.kind_of(words) == kind


@pytest.mark.parametrize("name, kind", [("The Car", "album"), ("Hold On - Single", "single"),
                                        ("Late Night - EP", "ep")])
def test_itunes_release_type(name, kind):
    assert itunes.kind_of({"collectionName": name}) == kind


def test_providers_in_their_order(monkeypatch):
    monkeypatch.delenv("EDITION_PROVIDERS")
    assert [name for name, _ in editions.enabled_providers()] == \
        ["musicbrainz", "discogs", "itunes"]
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    assert [name for name, _ in editions.enabled_providers()] == \
        ["discogs", "musicbrainz", "itunes"]
    monkeypatch.setenv("EDITION_PROVIDERS", "itunes, deezer")
    assert [name for name, _ in editions.enabled_providers()] == ["itunes"]


def test_discogs_release_by_its_id(web, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    answers["/releases/11"] = {"id": 11, "title": "Moon Safari", "artists": [{"name": "Air"}], "year": 1998,
                               "released": "1998-01-16", "country": "France",
                               "labels": [{"name": "Source", "catno": "7243 8 44978 1 7"}],
                               "formats": [{"name": "Vinyl", "descriptions": ["12\"", "EP"]}],
                               "genres": ["Electronic", "Pop"],
                               "identifiers": [{"type": "Barcode", "value": "724"}],
                               "tracklist": [{"type_": "track"}, {"type_": "heading"}, {"type_": "track"}],
                               "uri": "https://www.discogs.com/release/11-Air-Moon-Safari"}
    found = discogs.release("11")
    assert (found["title"], found["artist"], found["date"], found["label"], found["catalog"], found["tracks"],
            found["format"], found["barcode"], found["genres"], found["exact"]) == \
        ("Moon Safari", "Air", "1998-01-16", "Source", "7243 8 44978 1 7", 2, "Vinyl", "724",
         ["Electronic", "Pop"], True)
    assert found["releasetype"] == "ep"
    assert asked[0][0].endswith("/releases/11") and asked[0][2]["Authorization"] == "Discogs token=t0k"
    assert discogs.release("12") is None
