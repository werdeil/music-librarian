"""The albums whose tracks disagree on an album field, on the dashboard."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.web import library
from music_librarian.media import fields

EN = {"Accept-Language": "en"}


@pytest.fixture
def d(tmp_path, make_track, serve):
    root = tmp_path / "Music"
    for n in (1, 2, 3):
        make_track(root / f"A/B/0{n} T{n}.m4a", title=f"T{n}", artist="A",
                   albumartist=None if n == 3 else "A", album="B", track=n, disc=1,
                   disctotal=2 if n == 1 else None)
    for n in (1, 2):
        make_track(root / f"C/D/0{n} X{n}.flac", title=f"X{n}", artist="C", albumartist="C", album="D",
                   track=n, disc=1, disctotal=1, extra={"genre": "Pop" if n == 1 else "Rock"})
    for n in (1, 2):
        make_track(root / f"Compilations/E/0{n} Y{n}.flac", title=f"Y{n}", artist=f"Y{n}", album="E",
                   track=n, disc=1, disctotal=1, compilation=True,
                   extra={"genre": "Pop" if n == 1 else "Rock"})
    scan.run(root, tmp_path / "state", Log())
    return serve(root, tmp_path / "state", tmp_path / "Inbox")


ONE = {"discnumber": ["1"], "disctotal": ["1"]}
BY = {"albumartist": ["A"]}
COMPILATION = {"compilation": ["1"]}


@pytest.mark.parametrize("tags, mixed", [
    ([{"album": ["B"], **BY, **ONE}, {"album": ["B"], **BY, **ONE}], ()),
    ([{"albumartist": ["A"], **ONE}, {"album artist": ["A"], **ONE}], ()),
    ([{"albumartist": ["A"], **ONE}, ONE], ("albumartist",)),
    ([ONE, ONE], ("albumartist",)),                                         # only a compilation has none
    ([{**COMPILATION, **ONE}, {**COMPILATION, **ONE}], ()),
    ([{**COMPILATION, **ONE}, ONE], ("albumartist", "compilation")),
    ([{"discnumber": ["1/2"], **BY}, {"disctotal": ["2"], "discnumber": ["2"], **BY}], ()),
    ([{"discnumber": ["1/2"], **BY}, {"discnumber": ["2"], **BY}], ("disctotal",)),
    ([{"date": ["2011"], "genre": ["Pop"], **BY, **ONE}, {"year": ["2012"], "genre": ["Rock"], **BY, **ONE}],
     ("year", "genre")),
    ([{"genre": ["Pop"], **COMPILATION, **BY, **ONE}, {"genre": ["Rock"], **BY, **ONE}],
     ("genre", "compilation")),
    ([{"album": ["B"], **BY}, {"album": ["B"], **BY}], ("disc", "disctotal")),   # 1/1 at least
    ([{"discnumber": ["1/1"], **BY}, {"discnumber": ["1"], "totaldiscs": ["1"], **BY}], ()),
    ([{"discnumber": ["1/1"], **BY}, {"disctotal": ["1"], **BY}], ("disc",)),
])
def test_mixed_fields(tags, mixed):
    assert library.mixed_fields(tags) == mixed


def test_tile_and_list(d, cta, settled):
    home = settled(lambda: d.client.get("/", headers=EN)).get_data(as_text=True)
    assert cta(home, "mixed") == (3, "/library/mixed")
    page = d.client.get("/library/mixed", headers=EN).get_data(as_text=True)
    assert '<span class="tile-value">3</span> <span>albums to fix</span>' in page
    assert "folder=Compilations/E" in page                           # one genre on a compilation too
    assert page.index("folder=A/B") < page.index("folder=C/D")       # the most fields first
    assert '<span class="work-detail muted">Album artist, Discs</span>' in page
    assert '<span class="work-detail muted">Genre</span>' in page
    assert 'href="/library/album?folder=C/D&amp;list=mixed&amp;at=1"' in page


def test_album_page_in_the_list(d):
    page = d.client.get("/library/album?folder=A/B&list=mixed&at=0", headers=EN).get_data(as_text=True)
    assert 'href="/library/mixed">' in page and "Inconsistent albums</a>" in page
    assert 'action="/library/album/later"' in page and 'name="list" value="mixed"' in page
    assert '<button type="submit" class="primary">Later</button>' in page
    assert 'data-spread="album.albumartist"' in page


def test_album_put_off_goes_to_the_end_of_the_list(d):
    later = {"csrf": d.token, "folder": "A/B", "list": "mixed", "at": "0"}
    response = d.client.post("/library/album/later", data=later)
    assert response.location.endswith("/library/album?folder=C/D&list=mixed&at=0")
    assert "Album 2 of 3" in d.client.get(response.location, headers=EN).get_data(as_text=True)
    listed = d.client.get("/library/mixed", headers=EN).get_data(as_text=True)
    assert listed.index("C/D") < listed.index("A/B")
    reviews = d.client.get("/reviews", headers=EN).get_data(as_text=True)
    assert 'href="/library/album?folder=C/D&amp;list=mixed&amp;at=0">Review next</a>' in reviews
    assert d.client.post("/library/album/later", data={**later, "list": "repeats"}).status_code == 404


def test_no_album_inconsistent(tmp_path, make_track, serve):
    root = tmp_path / "Music"
    make_track(root / "A/B/01 T.m4a", title="T", artist="A", albumartist="A", album="B", track=1,
               disc=1, disctotal=1)
    scan.run(root, tmp_path / "state", Log())
    page = serve(root, tmp_path / "state", tmp_path / "Inbox").client.get("/library/mixed", headers=EN)
    assert "The tracks of every album agree on its fields." in page.get_data(as_text=True)


def test_card_on_the_reviews_page(d):
    page = d.client.get("/reviews", headers=EN).get_data(as_text=True)
    at = page.index("Albums with inconsistent fields</h2>")
    card = page[at:]
    assert page.index("Tracks without lyrics</h2>") < at
    assert '<span class="tile-value">3</span> <span>albums to fix</span>' in card
    assert 'href="/library/mixed">See the list</a>' in card
    assert 'href="/library/album?folder=A/B&amp;list=mixed&amp;at=0">Review next</a>' in card


def test_an_album_without_its_disc_numbers(tmp_path, make_track, serve):
    root = tmp_path / "Music"
    for n in (1, 2):
        make_track(root / f"A/B/0{n} T.m4a", title="T", artist="A", albumartist="A", album="B", track=n)
    scan.run(root, tmp_path / "state", Log())
    page = serve(root, tmp_path / "state", tmp_path / "Inbox").client.get("/library/mixed", headers=EN)
    assert '<span class="work-detail muted">Disc, Discs</span>' in page.get_data(as_text=True)


def test_card_cleared(tmp_path, make_track, serve):
    root = tmp_path / "Music"
    make_track(root / "A/B/01 T.m4a", title="T", artist="A", albumartist="A", album="B", track=1,
               disc=1, disctotal=1)
    scan.run(root, tmp_path / "state", Log())
    page = serve(root, tmp_path / "state", tmp_path / "Inbox").client.get("/reviews", headers=EN)
    card = page.get_data(as_text=True).split("Albums with inconsistent fields</h2>")[1]
    card = card.split("</section>")[0]
    assert "No question left<" in card and "See the list" not in card


def test_album_fixed_leaves_the_counts_once_its_page_is_read(d):
    fields.write(str(d.ctx.root / "C/D/02 X2.flac"), "genre", ["Pop"])
    listed = lambda: d.client.get("/library/mixed", headers=EN).get_data(as_text=True)
    assert '<span class="tile-value">3</span> <span>albums to fix</span>' in \
        d.client.get("/reviews", headers=EN).get_data(as_text=True)   # the cache is not read again
    page = d.client.get("/library/album?folder=C/D&list=mixed&at=1", headers=EN).get_data(as_text=True)
    assert "Albums left: 2" in page and "C/D" not in listed()
    assert '<span class="tile-value">2</span> <span>albums to fix</span>' in \
        d.client.get("/reviews", headers=EN).get_data(as_text=True)
