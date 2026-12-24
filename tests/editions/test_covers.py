"""A sharper cover looked up on MusicBrainz and the Cover Art Archive, iTunes and Deezer, on recorded
answers and images made with ffmpeg."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import subprocess
import threading
import time

import pytest
import requests

from music_librarian.deezer import client
from music_librarian.editions import common, covers, discogs, itunes, musicbrainz
from music_librarian.editions.covers import Release, likeness, matching, normalized
from music_librarian.media import artwork

ALBUM = {"artist": "Dolly Parton", "title": "Coat of Many Colors", "mbid": ""}


class Answer:
    def __init__(self, status, payload=None, data=b""):
        self.status_code, self.payload, self.data, self.headers = status, payload, data, {}
        self.url = ""

    def json(self):
        return self.payload

    def iter_content(self, size):
        for i in range(0, len(self.data), size):
            yield self.data[i:i + size]


@pytest.fixture
def image(tmp_path):
    def make(width, height):
        out = tmp_path / f"{width}x{height}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=red:s={width}x{height}",
                        "-frames:v", "1", str(out)], check=True)
        return out.read_bytes()
    return make


@pytest.fixture
def web(monkeypatch):
    """The URLs asked, each answered by the first of `answers` ({url part: Answer or JSON}) that
    matches, 404 without one."""
    asked, answers = [], {}
    monkeypatch.setattr(covers, "ENOUGH", 10 ** 6)   # no source left running behind a test

    def answer(url, params=None):
        asked.append((url, params))
        for part, found in answers.items():
            if part in url and (not callable(found) or found(params)):
                found = found(params) if callable(found) else found
                return found if isinstance(found, Answer) else Answer(200, found)
        missing = Answer(404, {})
        missing.url = url
        return missing
    monkeypatch.setattr(requests, "get", lambda url, params=None, **_kw: answer(url, params))
    monkeypatch.setattr(requests.Session, "request",
                        lambda _self, _method, url, params=None, **_kw: answer(url, params))
    for module in (musicbrainz, itunes, discogs, client):
        monkeypatch.setattr(module, "INTERVAL", 0)
    return asked, answers


def test_names_normalized():
    assert normalized("Dolly Parton & Friends (Live) [Remastered]") == "dolly parton and friends"
    assert normalized("The Électrique, Vol. 2 - Deluxe Edition") == "electrique 2"
    assert normalized("Best-of: Single Version EP") == "best of"


def test_numbers_must_be_the_same():
    assert likeness("French Bastard Live", "French Bastard Live 2") == 0
    assert likeness("Volume 1", "Vol 2") == 0
    assert likeness("Coat of Many Colors", "Coat Of Many Colours") >= covers.LIKE


@pytest.mark.parametrize("artist, title", [("Ivan B", "Only Sometimes"),
                                           ("Mike Cuozzo", "Coat of Many Colors"),
                                           ("Dolly Parton", "Coat of Many Colors 2")])
def test_false_positives_left_out(artist, title):
    assert matching(ALBUM, Release(artist, title, ()), False) is None


def test_an_artist_alike_by_one_word_left_out():
    album = {"artist": "Mighty Mike", "title": "Sometimes"}
    assert matching(album, Release("Mike Cuozzo", "Sometimes", ()), False) is None
    assert matching({"artist": "Dolly Parton", "title": "Sometimes"}, Release("Ivan B", "Only Sometimes", ()),
                    False) is None


def test_exact_only_for_case_accents_and_spaces():
    assert matching(ALBUM, Release("DOLLY  PARTON", "Coat of Many Côlors", ()), False) == (1.0, True)
    score, exact = matching(ALBUM, Release("Dolly Parton", "Coat of Many Colors (Remastered)", ()), False)
    assert score == 1.0 and not exact
    assert not matching(ALBUM, Release("Dolly Parton", "Coat of Many Colours", ()), False)[1]


def test_title_alone_takes_only_a_distinctive_title_the_same():
    assert matching(ALBUM, Release("Someone Else", "Coat of Many Colors", ()), True) == (1.0, False)
    assert matching(ALBUM, Release("Someone Else", "Coat of Many Colours", ()), True) is None
    for title in ("Hits", "Best Of", "Greatest"):
        album = {"artist": "A", "title": title}
        assert matching(album, Release("B", title, ()), True) is None


def test_itunes_urls_largest_first():
    url = "https://is1.mzstatic.com/image/thumb/x/100x100bb.jpg"
    assert covers.itunes_urls(url) == ("https://is1.mzstatic.com/image/thumb/x/100000x100000-999.jpg",
                                       "https://is1.mzstatic.com/image/thumb/x/1200x1200bb.jpg",
                                       "https://is1.mzstatic.com/image/thumb/x/600x600bb.jpg")


def test_shrunk_to_2000_px(image):
    data, dims = covers.shrunk(image(2400, 1200))
    assert dims == ("jpeg", 2000, 1000) and artwork.image_size(data) == dims
    small = image(500, 400)
    assert covers.shrunk(small) == (small, ("jpeg", 500, 400))


def search_answers(answers, image):
    answers["musicbrainz.org/ws/2/release-group"] = {"release-groups": [
        {"id": "rg1", "title": "Coat of Many Colors", "artist-credit": [{"name": "Dolly Parton"}]}]}
    answers["coverartarchive.org/release-group/rg1/front"] = Answer(200, data=image(500, 500))
    answers["itunes.apple.com/search"] = {"results": [
        {"collectionType": "Album", "artistName": "Dolly Parton", "collectionName": "Coat of Many Colors",
         "artworkUrl100": "https://is1.mzstatic.com/a/100x100bb.jpg"}]}
    answers["mzstatic.com/a/1200x1200bb.jpg"] = Answer(200, data=image(1200, 1200))
    answers["api.deezer.com/search/album"] = {"data": [
        {"title": "Coat Of Many Colors", "artist": {"name": "Dolly Parton"},
         "cover_xl": "https://cdn-images.dzcdn.net/xl.jpg",
         "cover_big": "https://cdn-images.dzcdn.net/big.jpg"}]}
    answers["dzcdn.net/xl.jpg"] = Answer(200, data=image(1000, 1000))


def test_every_source_asked_the_largest_kept(web, image):
    asked, answers = web
    search_answers(answers, image)
    found = covers.look_up(ALBUM, 250)
    c = found.candidate
    assert (c.source, c.width, c.height, c.exact, found.title_only) == ("itunes", 1200, 1200, True, False)
    assert c.url == "https://is1.mzstatic.com/a/1200x1200bb.jpg"
    assert artwork.image_size(c.data)[1:] == (1200, 1200)
    urls = [url for url, _ in asked]
    assert urls.index("https://is1.mzstatic.com/a/100000x100000-999.jpg") < urls.index(c.url)
    assert "https://is1.mzstatic.com/a/600x600bb.jpg" not in urls
    query = next(params for url, params in asked if url.endswith("/release-group"))["query"]
    assert query == 'releasegroup:"Coat of Many Colors" AND artist:"Dolly Parton"'
    assert "https://cdn-images.dzcdn.net/big.jpg" not in urls


def test_the_archive_original_only_without_its_thumbnail(web, image):
    asked, answers = web
    search_answers(answers, image)
    del answers["itunes.apple.com/search"], answers["api.deezer.com/search/album"]
    archive = "https://coverartarchive.org/release-group/rg1/front"
    assert covers.look_up(ALBUM, 250).candidate.url == archive + "-1200"
    assert archive not in [url for url, _p in asked]
    del answers["coverartarchive.org/release-group/rg1/front"]
    answers["rg1/front-1200"] = Answer(404)
    answers["rg1/front"] = Answer(200, data=image(500, 500))
    assert covers.look_up(ALBUM, 250).candidate.url == archive


def test_a_group_without_a_cover_asked_once(web):
    asked, answers = web
    answers["musicbrainz.org/ws/2/release-group"] = {"release-groups": [
        {"id": "rg1", "title": "Coat of Many Colors", "artist-credit": [{"name": "Dolly Parton"}]}]}
    assert covers.look_up(ALBUM, 250, told=lambda *_state: None).candidate is None
    assert {url for url, _p in asked if "coverartarchive" in url} == \
        {"https://coverartarchive.org/release-group/rg1/front-1200"}


@pytest.mark.parametrize("title,side,waited", [("Coat of Many Colors", 1200, False),
                                               ("Coat of Many Colors", 1100, True),
                                               ("Coat of Many Colors (Deluxe)", 1200, True)])
def test_an_exact_large_cover_waits_for_no_other(monkeypatch, image, title, side, waited):
    release, asked = threading.Event(), threading.Event()

    def slow(_album, _title_only):
        asked.set()
        assert release.wait(10)
        return []

    def quick(_album, _title_only):
        assert asked.wait(10)
        return [Release("Dolly Parton", title, ("https://is1.mzstatic.com/a.jpg",))]
    monkeypatch.setattr(covers, "SEARCHES", {"musicbrainz": slow, "itunes": quick})
    monkeypatch.setattr(covers, "sources", lambda: ("musicbrainz", "itunes"))
    monkeypatch.setattr(covers, "download", lambda _source, _url, data=image(side, side): data)
    left = []

    def told(_title_only, _asked, waiting):
        left.append(waiting)
        if waited and waiting == ("musicbrainz",):
            release.set()
    try:
        assert covers.look_up(ALBUM, 250, told=told).candidate.source == "itunes"
        assert left[-1] == (() if waited else ("musicbrainz",))
    finally:
        release.set()


def test_told_as_the_sources_answer(web):
    told = []
    covers.look_up(ALBUM, 250, told=lambda *state: told.append(state))
    assert [(alone, asked, len(waiting)) for alone, asked, waiting in told] == \
        [(alone, 3, left) for alone in (False, True) for left in (3, 2, 1, 0)]
    assert web[0]


def test_a_release_skipped_gives_the_next_largest(web, image):
    search_answers(web[1], image)
    first = covers.look_up(ALBUM, 250).candidate
    assert first.key == "https://is1.mzstatic.com/a/100000x100000-999.jpg"
    second = covers.look_up(ALBUM, 250, frozenset({first.key})).candidate
    assert (second.source, second.width) == ("deezer", 1000)
    assert second.key == "https://cdn-images.dzcdn.net/xl.jpg"
    third = covers.look_up(ALBUM, 250, frozenset({first.key, second.key})).candidate
    assert (third.source, third.width) == ("musicbrainz", 500)


def test_kept_only_when_sharper(web, image):
    search_answers(web[1], image)
    found = covers.look_up(ALBUM, 1200)
    assert found.candidate is None and found.largest == 1200
    assert covers.look_up(ALBUM, 1199).candidate.width == 1200


def test_title_alone_last(web, image):
    asked, answers = web
    answers["itunes.apple.com/search"] = lambda params: {"results": [
        {"collectionType": "Album", "artistName": "Various Artists", "collectionName": "Coat of Many Colors",
         "artworkUrl100": "https://is1.mzstatic.com/b/100x100bb.jpg"}]} if params["term"] == ALBUM["title"] \
        else {"results": []}
    answers["mzstatic.com/b/100000x100000-999.jpg"] = Answer(200, data=image(800, 800))
    found = covers.look_up(ALBUM, 250)
    assert found.title_only and not found.candidate.exact and found.candidate.artist == "Various Artists"
    assert [p["term"] for url, p in asked if url == itunes.SEARCH] == ["Dolly Parton Coat of Many Colors",
                                                                   "Coat of Many Colors"]
    asked.clear()
    found = covers.look_up({"artist": "Dolly Parton", "title": "Hits"}, 250)
    assert found.candidate is None and not found.title_only
    assert [p["term"] for url, p in asked if url == itunes.SEARCH] == ["Dolly Parton Hits"]


def test_no_artist_searches_any_title_alone(web, image):
    asked, answers = web
    answers["itunes.apple.com/search"] = {"results": [
        {"collectionType": "Album", "artistName": "B", "collectionName": title,
         "artworkUrl100": f"https://is1.mzstatic.com/{n}/100x100bb.jpg"}
        for n, title in enumerate(("Hit", "Hits"))]}
    answers["mzstatic.com/1/100000x100000-999.jpg"] = Answer(200, data=image(800, 800))
    found = covers.look_up({"artist": "", "title": "Hits", "mbid": "some-id"}, 250)
    assert found.title_only and found.candidate.title == "Hits" and not found.candidate.exact
    assert [p["term"] for url, p in asked if url == itunes.SEARCH] == ["Hits"]
    assert not any("some-id" in url for url, _p in asked)


def discogs_result(number, title, cover="https://i.discogs.com/{}.jpg"):
    return {"id": number, "title": title, "cover_image": cover.format(number)}


def test_discogs_asked_with_its_token_only(web, image, monkeypatch):
    asked, answers = web
    answers["api.discogs.com/database/search"] = {"results": [
        discogs_result(1, "Dolly Parton - Coat Of Many Colors", "https://st.discogs.com/spacer.gif"),
        discogs_result(2, "Dolly Parton - Jolene"),
        discogs_result(3, "Dolly Parton (2) - Coat Of Many Colors")]}
    answers["i.discogs.com/"] = Answer(200, data=image(600, 600))
    assert covers.look_up(ALBUM, 250).candidate is None
    assert not any("discogs" in url for url, _p in asked)
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    c = covers.look_up(ALBUM, 250).candidate
    assert (c.source, c.artist, c.exact, c.width, c.url) == \
        ("discogs", "Dolly Parton", True, 600, "https://i.discogs.com/3.jpg")
    assert [p for url, p in asked if url == discogs.SEARCH][0]["artist"] == "Dolly Parton"
    assert not any("spacer" in url for url, _p in asked)


def test_the_discogs_id_names_its_release(web, image, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    answers["api.discogs.com/releases/7"] = {
        "title": "Coat Of Many Colors", "artists": [{"name": "Dolly Parton (2)"}],
        "images": [{"type": "secondary", "uri": "https://i.discogs.com/back.jpg"},
                   {"type": "primary", "uri": "https://i.discogs.com/front.jpg"}]}
    answers["api.discogs.com/database/search"] = {"results": [
        discogs_result(8, "Dolly Parton - Coat Of Many Colors"),
        discogs_result(7, "Dolly Parton - Coat Of Many Colors")]}
    answers["i.discogs.com/"] = Answer(200, data=image(600, 600))
    first = covers.look_up(ALBUM | {"discogs": "7"}, 250).candidate
    assert first.url == "https://i.discogs.com/front.jpg"
    second = covers.look_up(ALBUM | {"discogs": "7"}, 250, frozenset({first.key})).candidate
    assert second.url == "https://i.discogs.com/8.jpg"
    assert not any("7.jpg" in url for url, _p in asked)


def test_a_compilation_on_discogs(web, image, monkeypatch):
    asked, answers = web
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    answers["api.discogs.com/database/search"] = {"results": [discogs_result(1, "Various - Hits")]}
    answers["i.discogs.com/"] = Answer(200, data=image(600, 600))
    c = covers.look_up({"artist": "Various Artists", "title": "Hits"}, 250).candidate
    assert (c.source, c.artist, c.exact) == ("discogs", "Various Artists", True)
    assert all("artist" not in p for url, p in asked if url == discogs.SEARCH)


def test_a_source_that_does_not_answer(web, image):
    asked, answers = web
    search_answers(answers, image)
    answers["api.deezer.com/search/album"] = Answer(500)
    del answers["itunes.apple.com/search"]
    found = covers.look_up(ALBUM, 250)
    assert found.unreachable == ["deezer"] and found.candidate.source == "musicbrainz"
    assert found.candidate.url == "https://coverartarchive.org/release-group/rg1/front-1200"
    assert covers.DEEZER_SEARCH in [url for url, _ in asked]


def test_the_mbid_names_its_release_group(web, image):
    asked, answers = web
    answers["musicbrainz.org/ws/2/release/m1"] = {"id": "m1", "release-group": {"id": "rg9", "title": "Coat"},
                                                  "artist-credit": [{"name": "Dolly Parton"}]}
    answers["coverartarchive.org/release-group/rg9/front"] = Answer(200, data=image(700, 700))
    found = covers.look_up({**ALBUM, "title": "Coat", "mbid": "m1"}, 250)
    assert found.candidate.url.endswith("/rg9/front-1200")
    assert [p["inc"] for url, p in asked if url.endswith("/release/m1")] == ["release-groups artist-credits"]


def test_no_metadata_asks_nothing(web):
    assert covers.look_up({"artist": "X", "title": ""}, 250) == covers.Found()
    assert not web[0]


def test_musicbrainz_asked_once_a_second_across_threads(monkeypatch):
    times = []
    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: times.append(time.monotonic()) or Answer(200, {}))
    last = [0.0]
    threads = [threading.Thread(target=common.get_json, args=("u", {}, last, 0.2)) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    times.sort()
    assert all(b - a >= 0.19 for a, b in zip(times, times[1:]))
