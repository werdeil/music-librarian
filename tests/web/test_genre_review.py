"""The review of the genres the validated list does not know (web/reviews.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import re
import sys

import pytest

from music_librarian import enrich, scan
from music_librarian.core.log import Log
from music_librarian.enrich import genres
from music_librarian.media import tags

EN = {"Accept-Language": "en"}


@pytest.fixture
def lib(tmp_path, make_track):
    root, state = tmp_path / "Music", tmp_path / "state"
    for n, genre in ((1, "Hip Hop"), (2, "Hip Hop"), (3, "Zydeco")):
        track = make_track(root / f"Jay-Z/Blueprint/0{n} T.m4a", title="T", artist="Jay-Z",
                           albumartist="Jay-Z", album="The Blueprint", track=n)
        tags.write_genre(track, genre)
    tags.write_genre(make_track(root / "Queen/Jazz/01 T.m4a", title="T", artist="Queen",
                                albumartist="Queen", album="Jazz", track=1), "Rock")
    state.mkdir()
    (state / "genres.txt").write_text("Rock\nRap / Hip-hop: rap\n", encoding="utf-8")
    scan.run(root, state, Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


def test_overview_and_question(d):
    assert '<span class="tile-value">2</span> <span>genres to validate</span>' in page(d, "/reviews")
    text = page(d, "/reviews/genres")
    assert "Hip Hop" in text and "Tracks: 2" in text and "Question 1 of 2" in text
    assert '<option value="" selected disabled>Pick a genre…</option>' in text
    assert '<option value="Rap / Hip-hop">' in text
    assert '<button type="submit" name="choice" value="alias" class="primary">' in text
    becomes = ('<span class="part">Hip Hop</span><span class="arrow">→</span>'
               '<span class="part known" data-target>')
    assert becomes + "…</span>" in text
    assert '<p class="parts"><span class="part known">Hip Hop</span></p>' in text
    text = page(d, "/reviews/genres?from=1")
    assert "Zydeco" in text and "Question 2 of 2" in text      # the known Rock is not counted


def test_alias_then_undo(d):
    response = d.client.post("/reviews/genres", data={"csrf": d.token, "genre": "Hip Hop", "choice": "alias",
                                                      "validated": "Rap / Hip-hop", "position": "0"})
    assert genres.load(d.state / "genres.txt")[genres.key("Hip Hop")] == "Rap / Hip-hop"
    text = page(d, response.location)
    recorded = ('<span class="part">Hip Hop</span><span class="arrow">→</span>'
                '<span class="part known">Rap / Hip-hop</span>')
    assert recorded in text and "Zydeco" in text
    d.client.post("/reviews/genres/undo", data={"csrf": d.token, "genre": "Rap / Hip-hop",
                                                "alias": "Hip Hop", "position": "0"})
    assert (d.state / "genres.txt").read_text(encoding="utf-8") == "Rock\nRap / Hip-hop: rap\n"


def test_new_genre_kept_as_it_is(d):
    assert 'name="name"' not in page(d, "/reviews/genres?from=1")
    d.client.post("/reviews/genres", data={"csrf": d.token, "genre": "Zydeco", "choice": "new",
                                           "name": "Renamed", "position": "1"})
    assert (d.state / "genres.txt").read_text(encoding="utf-8") == "Rock\nRap / Hip-hop: rap\nZydeco\n"
    assert '<span class="tile-value">1</span> <span>genres to validate</span>' in page(d, "/reviews")


@pytest.mark.parametrize("form", [
    {"genre": "RAP", "choice": "new"},                      # already a name of Rap / Hip-hop
    {"genre": "Zydeco", "choice": "alias", "validated": "Disco"},   # not a validated genre
])
def test_answers_refused(d, form):
    response = d.client.post("/reviews/genres", data={"csrf": d.token, **form})
    assert response.status_code == 400
    assert (d.state / "genres.txt").read_text(encoding="utf-8") == "Rock\nRap / Hip-hop: rap\n"


def test_without_a_list(d):
    (d.state / "genres.txt").unlink()
    assert "No genre list yet: the next scan writes it to" in page(d, "/reviews/genres")
    assert d.client.post("/reviews/genres", data={"csrf": d.token, "genre": "Zydeco",
                                                  "choice": "new"}).status_code == 404


def test_genres_pass_queued_from_the_reviews(d, lib, tmp_path, monkeypatch):
    calls = tmp_path / "calls.log"
    script = f"import sys; open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')"
    monkeypatch.setattr(enrich, "enrichers", lambda: [("genres", [sys.executable, "-c", script])])
    assert 'value="genres"' in page(d, "/reviews")
    d.client.post("/passes", data={"csrf": d.token, "command": "genres"})
    d.requests.tick(Log())
    assert calls.read_text(encoding="utf-8").splitlines() == [f"--dry-run {lib}"]


def test_validated_genres_page(d):
    assert "Validated genres (2)</a>" in page(d, "/reviews")
    text = page(d, "/reviews/genres/list")
    rows = re.findall(r"<tr>\s*<td>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>", text)
    assert rows == [("Rock", "", "1"), ("Rap / Hip-hop", "rap", "0")]


def test_validated_genres_page_without_a_list(d):
    (d.state / "genres.txt").unlink()
    assert "No genre list yet" in page(d, "/reviews/genres/list")


def test_later_puts_the_genre_last(d):
    text = page(d, "/reviews/genres")
    assert 'action="/reviews/genres/later" class="review-later"' in text
    assert 'name="later" value="Hip Hop"' in text
    d.client.post("/reviews/genres/later", data={"csrf": d.token, "later": "Hip Hop"})
    text = page(d, "/reviews/genres")
    assert "Zydeco" in text and "Question 2 of 2" in text
    assert "Hip Hop" in page(d, "/reviews/genres?from=1")


def test_the_list_opens_each_genre(d):
    text = page(d, "/reviews/genres/questions")
    assert re.findall(r'<span class="work-title">([^<]+)</span>', text) == ["Hip Hop", "Zydeco"]
    assert '<li><a href="/reviews/genres?from=1">' in text
    assert "Jay-Z/Blueprint" in text and "2 tracks" in text
    assert 'href="/reviews/genres/list">Validated genres (2)</a>' in text
    assert '<a class="button" href="/reviews/genres/questions">' in page(d, "/reviews/genres")


def test_the_list_waits_for_the_genre_list(d):
    (d.state / "genres.txt").unlink()
    text = page(d, "/reviews/genres/questions")
    assert "No genre list yet" in text and "work-rows" not in text
