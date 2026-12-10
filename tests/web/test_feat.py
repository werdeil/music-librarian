"""The guests in the title only on the dashboard: a track kept as it is from its album's page, the
list and the counts leaving it out, the file of the tracks kept shown and edited."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import html
import re
import threading

import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.split import guests

EN = {"Accept-Language": "en"}
DETAIL = '<span class="work-detail muted">'


@pytest.fixture
def lib(tmp_path, make_track):
    make_track = partial(make_track, disc=1, disctotal=1, albumartist="A", album="One")
    root = tmp_path / "Music"
    make_track(root / "A/One/01 Song.flac", title="Song (feat. E)", artist="A", track=1)
    make_track(root / "A/One/02 Duet.flac", title="Duet (feat. B)", artist="A; B", track=2)
    make_track(root / "A/One/03 Boogie.flac", title="Boogie (feat. Earth, Wind & Fire)",
               artist="A; Earth, Wind & Fire", track=3)
    make_track(root / "C/Two/01 X.flac", title="X (feat. Y)", artist="C", albumartist="C", album="Two",
               track=1)
    scan.run(root, tmp_path / "state", Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


@pytest.fixture
def built(d, settled):
    """The page at `url` once the album list is built."""
    return lambda url: settled(lambda: page(d, url))


def keep(d, file, wanted="1", folder="A/One"):
    return d.client.post("/library/track/feat/kept",
                         data={"csrf": d.token, "folder": folder, "file": file, "kept": wanted})


def panel(d, folder="A/One", **place):
    text = page(d, f"/library/album?folder={folder}" + "".join(f"&{k}={v}" for k, v in place.items()))
    found = re.search(r'<details class="advanced feat-guests"( open)?>(.*?)</details>', text, re.S)
    return found and (bool(found[1]), html.unescape(found[2]))


def test_the_album_page_lists_its_guests_in_the_title_only(d):
    opened, shown = panel(d)
    assert opened and "Guests in the title only <span" in shown and "· 2 to review" in shown
    assert "<strong>Song (feat. E)</strong> <span class=\"muted\">· not in the artist: E" in shown
    assert "not in the artist: Earth, Wind, Fire" in shown and "Duet" not in shown
    assert shown.count("data-feat-kept=") == 2 and " checked" not in shown


def test_a_track_kept_leaves_the_list_without_a_rebuild(d, built):
    assert DETAIL + "2 / 3</span>" in built("/library/feat")
    assert 'Feat. to review <span class="muted">(3)</span>' in page(d, "/library?view=tracks")
    assert keep(d, "03 Boogie.flac").get_json() == {"kept": True}
    assert (d.state / guests.FILE).read_text(encoding="utf-8").splitlines()[-1] == \
        "A; Earth, Wind & Fire — Boogie (feat. Earth, Wind & Fire)"
    listed = page(d, "/library/feat")
    assert DETAIL + "1 / 3</span>" in listed and 'href="/reviews/feat/kept">Kept (1)</a>' in listed
    assert not any(thread.name == "web-build" for thread in threading.enumerate())
    tracks = page(d, "/library?only=feat&view=tracks")
    assert "Song (feat. E)" in tracks and "Boogie" not in tracks
    assert 'Feat. to review <span class="muted">(2)</span>' in page(d, "/library?view=tracks")
    opened, shown = panel(d)
    assert opened and "· 1 to review" in shown
    assert re.search(r'data-file="03 Boogie.flac"[^>]* checked>', shown)
    assert keep(d, "03 Boogie.flac", "0").get_json() == {"kept": False}
    assert DETAIL + "2 / 3</span>" in page(d, "/library/feat")


def test_an_album_all_kept_leaves_the_work_list(d, built):
    built("/library/feat")
    keep(d, "01 Song.flac")
    keep(d, "03 Boogie.flac")
    opened, shown = panel(d, list="feat", at=0)
    assert not opened and "· 2 kept as they are" in shown
    listed = page(d, "/library/feat")
    assert "A/One" not in listed and "list=feat&amp;at=0" in listed and "C/Two" in listed
    response = d.client.post("/library/album/later", data={"csrf": d.token, "folder": "A/One", "list": "feat",
                                                           "at": "0"})
    assert response.location.endswith("/library/album?folder=C/Two&list=feat&at=0")


def test_later_turns_into_next_once_every_track_is_kept(d, built):
    built("/library/feat")
    text = page(d, "/library/album?folder=C/Two&list=feat&at=1")
    assert 'data-sorted-out="Next"\n                data-list="feat"><span data-label>Later</span>' in text
    assert panel(d, "C/Two")[1].count("data-feat-kept=") == 1


def test_the_reviews_card_and_the_file_of_the_tracks_kept(d, built):
    card = built("/reviews")
    card = card[card.index("Guests in the title only</h2>"):]
    assert 'href="/reviews/feat/kept">Kept (0)</a>' in card
    keep(d, "01 X.flac", folder="C/Two")
    rules = page(d, "/reviews/feat/kept")
    assert "<tr><td>C</td><td>X (feat. Y)</td></tr>" in rules and "feat-kept.txt" in rules
    assert 'href="/reviews/edit/feat"' in rules
    read = re.search(r'name="read" value="([^"]*)"', page(d, "/reviews/edit/feat"))[1]
    response = d.client.post("/reviews/edit/feat", headers=EN,
                             data={"csrf": d.token, "text": "C — X (feat. Y)\nnothing here\n", "read": read})
    assert response.status_code == 400
    assert "Line 2: expected “ARTIST — TITLE”, with an artist and a title." in \
        html.unescape(response.get_data(as_text=True))
    response = d.client.post("/reviews/edit/feat", data={"csrf": d.token, "text": "A — Song (feat. E)\n",
                                                         "read": read})
    assert response.status_code == 302 and response.location.startswith("/reviews/feat/kept?saved=")
    listed = page(d, "/library/feat")                     # X is no longer kept, Song is
    assert DETAIL + "1 / 3</span>" in listed and "folder=C/Two" in listed


@pytest.mark.parametrize("folder, file", [("A/One", "../One/01 Song.flac"), ("../", "x"),
                                          ("A/One", "gone.flac")])
def test_a_track_outside_the_library_is_not_kept(d, folder, file):
    response = keep(d, file, folder=folder)
    assert response.status_code == 404 and not (d.state / guests.FILE).exists()
