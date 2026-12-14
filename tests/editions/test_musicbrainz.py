"""MusicBrainz as an edition provider: the release an MBID or a barcode names, else a search."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest
import requests

from music_librarian.editions import common, musicbrainz
from music_librarian.editions.common import ProviderUnavailable

RELEASE = {
    "id": "r1", "title": "Will of the People", "date": "2022-08-26", "country": "XE", "barcode": "1234",
    "artist-credit": [{"name": "Muse", "joinphrase": ""}], "track-count": 10,
    "label-info": [{"catalog-number": "WMG1", "label": {"name": "Warner"}},
                   {"catalog-number": None, "label": {"name": "Warner"}}],
    "media": [{"format": "CD", "track-count": 10}],
    "genres": [{"name": "rock", "count": 1}, {"name": "alternative rock", "count": 3}],
    "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]},
}


class Answer:
    def __init__(self, status, payload, headers=None):
        self.status_code, self.payload, self.headers = status, payload, headers or {}

    def json(self):
        return self.payload


@pytest.fixture
def mb(monkeypatch):
    """The requests MusicBrainz is asked, answered from `answers` in turn."""
    asked, answers = [], []

    def get(url, params=None, headers=None, **_kwargs):
        asked.append((url, params, headers))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(musicbrainz, "INTERVAL", 0)
    return asked, answers


def test_edition():
    assert musicbrainz.edition(RELEASE, exact=True) == {
        "title": "Will of the People", "artist": "Muse", "date": "2022-08-26", "country": "XE",
        "label": "Warner", "catalog": "WMG1", "barcode": "1234", "tracks": 10, "format": "CD",
        "genres": ["alternative rock", "rock"], "releasetype": "album",
        "url": "https://musicbrainz.org/release/r1", "exact": True}


@pytest.mark.parametrize("group, kind", [
    ({"primary-type": "EP"}, "ep"), ({"primary-type": "Single"}, "single"),
    ({"primary-type": "Album", "secondary-types": ["Live"]}, "live"),
    ({"primary-type": "Album", "secondary-types": ["Soundtrack"]}, "soundtrack"),
    ({"primary-type": "Broadcast"}, ""), ({}, ""),
])
def test_release_type_of_the_release_group(group, kind):
    assert musicbrainz.edition({**RELEASE, "release-group": group})["releasetype"] == kind


def test_mbid_first(mb):
    asked, answers = mb
    answers.append(Answer(200, RELEASE))
    found = musicbrainz.fetch({"artist": "Muse", "title": "W", "mbid": "r1", "barcode": "1234"})
    assert [e["url"] for e in found] == ["https://musicbrainz.org/release/r1"] and found[0]["exact"]
    assert asked[0][0] == "https://musicbrainz.org/ws/2/release/r1" and "genres" in asked[0][1]["inc"]
    assert "release-groups" in asked[0][1]["inc"]
    assert "music-librarian" in asked[0][2]["User-Agent"]


def test_unknown_mbid_then_barcode_then_search(mb):
    asked, answers = mb
    answers += [Answer(404, {}), Answer(200, {"releases": []}), Answer(200, {"releases": [RELEASE]})]
    found = musicbrainz.fetch({"artist": 'Mu"se', "title": "Will", "mbid": "x", "barcode": "1234"})
    assert len(found) == 1 and not found[0]["exact"]
    assert asked[1][1]["query"] == 'barcode:"1234"'
    assert asked[2][1]["query"] == 'release:"Will" AND artist:"Mu\\"se"'


def test_a_compilation_searched_by_various_artists(mb):
    asked, answers = mb
    answers.append(Answer(200, {"releases": [RELEASE]}))
    musicbrainz.fetch({"artist": "Various Artists", "title": "Hits", "various": True})
    assert asked[0][1]["query"] == 'release:"Hits" AND arid:89ad4ac3-39f7-470e-963a-56509c546377'


def test_unreachable(mb, monkeypatch):
    _, answers = mb
    monkeypatch.setattr(common.time, "sleep", lambda _s: None)
    answers.append(requests.ConnectionError("down"))
    with pytest.raises(ProviderUnavailable):
        musicbrainz.fetch({"artist": "Muse", "title": "Will"})
    answers += [Answer(503, {})] * (common.BUSY_TRIES + 1)
    with pytest.raises(ProviderUnavailable):
        musicbrainz.fetch({"artist": "Muse", "title": "Will"})
    assert not answers


def test_busy_asked_again_after_longer_and_longer_waits(mb, monkeypatch):
    asked, answers = mb
    slept = []
    monkeypatch.setattr(common.time, "sleep", slept.append)
    answers += [Answer(503, {}), Answer(503, {}), Answer(503, {}), Answer(200, {"releases": [RELEASE]})]
    assert len(musicbrainz.fetch({"artist": "Muse", "title": "Will"})) == 1
    assert len(asked) == 4 and [w for w in slept if w >= 2] == [2.0, 4.0, 8.0]


@pytest.mark.parametrize("headers, waited", [({"Retry-After": "3"}, 3.0), ({}, 2.0),
                                             ({"Retry-After": "120"}, 10.0), ({"Retry-After": "soon"}, 2.0)])
def test_busy_asked_once_more_after_the_wait_it_names(mb, monkeypatch, headers, waited):
    asked, answers = mb
    slept = []
    monkeypatch.setattr(common.time, "sleep", slept.append)
    answers += [Answer(429, {}, headers), Answer(200, {"releases": [RELEASE]})]
    assert len(musicbrainz.fetch({"artist": "Muse", "title": "Will"})) == 1
    assert len(asked) == 2 and waited in slept
