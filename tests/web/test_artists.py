"""The library's artists and an artist's page (web/artists.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import html
import re

import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.dedupe import aliases

EN = {"Accept-Language": "en"}


@pytest.fixture
def lib(tmp_path, make_track):
    make_track = partial(make_track, disc=1, disctotal=1)
    root = tmp_path / "Music"
    for i in range(3):
        make_track(root / f"-M-/Mister/0{i} T{i}.m4a", title=f"T{i}", artist="-M-", albumartist="-M-",
                   album="Mister", composer="Matthieu Chedid")
    make_track(root / "Vanessa Paradis/Divinidylle/01 T.m4a", title="T", artist="Vanessa Paradis",
               albumartist="Vanessa Paradis", album="Divinidylle",
               composer="Matthieu Chedid; Vanessa Paradis; -M-")
    make_track(root / "Louis Chedid/Ainsi/01 T.m4a", title="T", artist="Louis Chedid",
               albumartist="Louis Chedid", album="Ainsi", composer="Louis Chedid")
    scan.run(root, tmp_path / "state", Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


def rows(text):
    return re.findall(r'<a href="/library/artist\?name=[^"]*">([^<]*)</a></td>\s*'
                      r'<td class="number">(\d+)</td>', text)


def test_artists_found_by_name_whatever_their_field(d):
    text = page(d, "/library?q=chedid&view=artists")
    assert "Artists: 2" in text
    assert rows(text) == [("Louis Chedid", "1"), ("Matthieu Chedid", "2")]
    assert "No artist matches" in page(d, "/library?q=nobody&view=artists")


def test_artists_kept_by_the_search_conditions(d):
    text = page(d, "/library?view=artists&c=albumartist:is:Louis%20Chedid")
    assert [name for name, _ in rows(text)] == ["Louis Chedid"]


def test_the_artists_found_downloaded_as_text(d, settled):
    settled(lambda: page(d, "/library?view=artists"))
    before = sorted((p.name, p.stat().st_mtime_ns) for p in d.state.rglob("*") if p.is_file())
    text = html.unescape(page(d, "/library?q=chedid&view=artists"))
    assert 'href="/library/artists.tsv?q=chedid&view=artists" download>' in text
    response = d.client.get("/library/artists.tsv?q=chedid&view=artists")
    assert response.headers["Content-Disposition"] == "attachment; filename=artists.tsv"
    assert response.get_data(as_text=True) == ("name\talbums\talbumartist\tartist\tcomposer\n"
                                               "Louis Chedid\t1\t1\t1\t1\n"
                                               "Matthieu Chedid\t2\t0\t0\t4\n")
    whole = d.client.get("/library/artists.tsv").get_data(as_text=True).splitlines()
    assert whole == ["name\talbums\talbumartist\tartist\tcomposer", "-M-\t2\t3\t3\t1",
                     "Louis Chedid\t1\t1\t1\t1", "Matthieu Chedid\t2\t0\t0\t4", "Vanessa Paradis\t1\t1\t1\t1"]
    assert sorted((p.name, p.stat().st_mtime_ns) for p in d.state.rglob("*") if p.is_file()) == before


def test_artist_page_counts_each_field_and_lists_the_albums(d):
    text = page(d, "/library/artist?name=Matthieu%20Chedid")
    assert "Composer ·</span> 4 tracks" in text and "Albums: 2" in text
    assert "/library/album?folder=-M-/Mister" in text and "Divinidylle" in text
    assert "No track credits this name any more." in page(d, "/library/artist?name=Nobody")
    assert d.client.get("/library/artist").status_code == 404


def test_album_page_links_its_artist(d):
    assert '<a href="/library/artist?name=Vanessa+Paradis">Vanessa Paradis</a>' in page(
        d, "/library/album?folder=Vanessa%20Paradis/Divinidylle")


def rename(d, old, new, apply=False):
    form = {"csrf": d.token, "name": old, "new": new, **({"apply": "1"} if apply else {})}
    return d.client.post("/library/artist", data=form, headers=EN)


def test_rename_previewed_then_applied_as_a_tag_pass(d):
    text = rename(d, "Matthieu Chedid", "-M-").get_data(as_text=True)
    assert "<del>Matthieu Chedid; Vanessa Paradis; -M-</del> → <ins>-M-; Vanessa Paradis</ins>" in text
    assert not (d.state / aliases.FILE).exists()
    assert rename(d, "Matthieu Chedid", "-M-", apply=True).status_code == 302
    assert aliases.load(d.state / aliases.FILE, print)[0] == {"matthieu chedid": "-M-"}
    [asked] = d.requests.pending()
    assert (asked.command, asked.apply) == ("tag", True)
    assert sorted((path, field, value) for path, field, value, _ in asked.options["edits"]) == [
        *[(f"-M-/Mister/0{i} T{i}.m4a", "composer", "-M-") for i in range(3)],
        ("Vanessa Paradis/Divinidylle/01 T.m4a", "composer", "-M-; Vanessa Paradis")]


def test_rename_refused_when_it_closes_a_loop(d):
    aliases.update(d.state / aliases.FILE, add=[("M", "=>", "-M-")])
    response = rename(d, "-M-", "M")
    assert response.status_code == 409
    assert "“-M- → M → -M-” leads back to itself." in html.unescape(response.get_data(as_text=True))
    assert not d.requests.pending()


def test_rename_to_the_same_name_changes_nothing(d):
    assert rename(d, "-M-", " -M- ").status_code == 302
    assert not d.requests.pending() and not (d.state / aliases.FILE).exists()
