"""The release types on the dashboard: the review of those their list does not know, the albums
without one (web/reviews.py, web/albums.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest

from music_librarian import releasetypes, scan
from music_librarian.core.log import Log
from music_librarian.media import fields

EN = {"Accept-Language": "en"}


@pytest.fixture
def lib(tmp_path, make_track):
    root, state = tmp_path / "Music", tmp_path / "state"
    for n, kind in ((1, "Mixtape"), (2, "Mixtape"), (3, "Extended Play")):
        fields.write(make_track(root / f"Jay-Z/Blueprint/0{n} T.m4a", title="T", artist="Jay-Z",
                                albumartist="Jay-Z", album="The Blueprint", track=n), "releasetype", [kind])
    fields.write(make_track(root / "Queen/Jazz/01 T.m4a", title="T", artist="Queen", albumartist="Queen",
                            album="Jazz", track=1), "releasetype", ["album"])
    for n in (1, 2):
        make_track(root / f"Queen/Opera/0{n} T.m4a", title="T", artist="Queen", albumartist="Queen",
                   album="Opera", track=n)
    scan.run(root, state, Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


def test_overview_list_and_question(d):
    text = page(d, "/reviews")
    assert '<span class="tile-value">2</span> <span>albums with a type to fix</span>' in text
    assert "albums without a type" not in text and "types to validate" not in text
    assert 'href="/library/untyped">See the list' in text
    assert 'href="/reviews/releasetypes/list">Answers (6)' in text
    text = page(d, "/reviews/releasetypes/questions")
    assert "mixtape" in text and "extended play" in text
    assert 'href="/reviews/releasetypes/list">Answers (6)' in text
    text = page(d, "/reviews/releasetypes")
    assert "Question 1 of 2" in text and "mixtape" in text and "Tracks: 2" in text
    assert '<option value="ep">EP</option>' in text
    assert '<option value="" selected disabled>Pick a type…' in text


def test_alias_then_undo_writes_the_list(d):
    path = releasetypes.list_path(d.state)
    response = d.client.post("/reviews/releasetypes", data={"csrf": d.token, "genre": "extended play",
                                                            "choice": "alias", "validated": "ep"})
    assert releasetypes.entries(path)[1] == ("ep", ["extended play"])
    text = page(d, response.location)
    recorded = ('<span class="part">extended play</span><span class="arrow">→</span>'
                '<span class="part known">ep')
    assert recorded in text
    d.client.post("/reviews/releasetypes/undo",
                  data={"csrf": d.token, "genre": "ep", "alias": "extended play"})
    assert releasetypes.entries(path)[1] == ("ep", [])


def test_new_type_added_in_lower_case(d):
    d.client.post("/reviews/releasetypes", data={"csrf": d.token, "genre": "mixtape", "choice": "new"})
    assert releasetypes.validated(releasetypes.list_path(d.state))[-1] == "mixtape"
    assert '<span class="tile-value">2</span> <span>albums with a type to fix</span>' in page(d, "/reviews")
    assert "Types outside the list (1)" in page(d, "/library/untyped")
    assert '<option value="mixtape">Mixtape</option>' in page(d, "/library/album?folder=Queen/Opera")
    assert "<td>Mixtape</td>" in page(d, "/reviews/releasetypes/list")


@pytest.mark.parametrize("form", [{"genre": "EP", "choice": "new"},
                                  {"genre": "mixtape", "choice": "alias", "validated": "disco"}])
def test_answers_refused(d, form):
    assert d.client.post("/reviews/releasetypes", data={"csrf": d.token, **form}).status_code == 400
    assert not releasetypes.list_path(d.state).exists()


def test_the_list_page_and_its_editor(d):
    text = page(d, "/reviews/releasetypes/list")
    assert "Validated release types" in text and "<td>EP</td>" in text and "release-types.txt" in text
    text = page(d, "/reviews/edit/releasetypes")
    assert "soundtrack" in text


def test_albums_without_a_type_or_with_one_outside_the_list(d):
    text = page(d, "/library/untyped")
    assert "Albums with a release type to fix" in text and "Queen/Opera" in text and "Jay-Z/Blueprint" in text
    assert "Queen/Jazz" not in text
    assert "No type" in text and "extended play not listed, mixtape not listed" in text
    assert 'href="/reviews/releasetypes/questions">Types outside the list (2)' in text
    assert 'href="/reviews/releasetypes/list">Answers (6)' in text
    assert 'href="/library/untyped">' in page(d, "/reviews/releasetypes/questions")


def test_answers_applied_by_a_pass(d):
    d.client.post("/reviews/releasetypes", data={"csrf": d.token, "genre": "extended play",
                                                 "choice": "alias", "validated": "ep"})
    d.client.post("/passes", data={"csrf": d.token, "command": "releasetypes", "review": "1"})
    [asked] = d.requests.pending()
    assert asked.command == "releasetypes" and not asked.apply


def test_an_album_opened_from_the_list_goes_on_to_the_next(d):
    text = page(d, "/library/album?folder=Queen/Opera&list=untyped")
    assert 'href="/library/untyped' in text and "Release type" in text


def test_one_call_to_action_on_the_overview(d, cta):
    text = page(d, "/")
    assert cta(text, "releasetypes") == (2, "/library/untyped") and "with a release type to fix" in text
    assert cta(text, "untyped") is None


def test_the_type_field_marked_while_a_track_lacks_one(d):
    lacking = '<select name="album.releasetype" class="marked" title="Tracks hold none">'
    assert lacking in page(d, "/library/album?folder=Queen/Opera&list=untyped")
    assert lacking not in page(d, "/library/album?folder=Queen/Jazz")


def test_the_type_field_marked_while_outside_the_list(d):
    for n in (1, 2, 3):
        fields.write(d.ctx.root / f"Jay-Z/Blueprint/0{n} T.m4a", "releasetype", ["mixtape"])
    outside = '<select name="album.releasetype" class="marked" title="Outside the list of release types">'
    assert outside in page(d, "/library/album?folder=Jay-Z/Blueprint")
    jazz = page(d, "/library/album?folder=Queen/Jazz")
    assert '<select name="album.releasetype">' in jazz


def test_an_editions_type_taken_only_from_the_list(d, monkeypatch):
    from music_librarian import editions   # pylint: disable=import-outside-toplevel
    found = {"title": "Opera", "artist": "Queen", "date": "1975", "country": "", "label": "", "catalog": "",
             "barcode": "", "tracks": 2, "format": "", "genres": [], "url": "https://mb/r1", "exact": True}
    monkeypatch.setenv("EDITION_PROVIDERS", "musicbrainz")
    monkeypatch.setitem(editions.PROVIDERS, "musicbrainz",
                        lambda _album: [dict(found, releasetype="ep"),
                                        dict(found, date="1976", releasetype="demo")])
    text = d.client.post("/library/album/editions", data={"csrf": d.token, "folder": "Queen/Opera"},
                         headers=EN).get_data(as_text=True)
    assert 'data-pick-releasetype="ep"' in text and 'data-pick-releasetype="demo"' not in text
    assert '<span class="muted" title="Outside the list of release types">demo</span>' in text


def test_an_album_partly_typed_shows_how_many_lack_one(d):
    fields.write(d.ctx.root / "Queen/Opera/01 T.m4a", "releasetype", ["album"])
    page(d, "/library/album?folder=Queen/Opera")   # the album list notes what its page read
    assert "1/2 without a type" in page(d, "/library/untyped")


def test_album_typed_leaves_the_list_once_its_page_is_read(d):
    for n in (1, 2):
        fields.write(d.ctx.root / f"Queen/Opera/0{n} T.m4a", "releasetype", ["album"])
    page(d, "/library/untyped")   # the list built before the files changed
    text = page(d, "/library/album?folder=Queen/Opera&list=untyped&at=0")
    assert "Albums left: 1" in text
    assert "Queen/Opera" not in page(d, "/library/untyped")
