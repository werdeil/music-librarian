"""The guests in the title only on the dashboard: the titles marked on an album's page, kept as they
are one by one or the whole album at once, the list and the counts leaving them out, the file of
the tracks kept shown and edited."""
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


def album(d, folder="A/One", **place):
    address = f"/library/album?folder={folder}" + "".join(f"&{k}={v}" for k, v in place.items())
    return html.unescape(page(d, address))


def row(text, file):
    """The table row of the track `file` on an album's page."""
    return re.search(r'<tr[^>]*data-row=[^>]*>(?:(?!</tr>).)*data-file="' + re.escape(file)
                     + r'"(?:(?!</tr>).)*</tr>', text, re.S)[0]


def test_the_album_page_marks_the_titles_naming_a_guest_the_artist_lacks(d):
    text = album(d)
    assert "class=\"warning\"" not in text
    song = row(text, "01 Song.flac")
    assert song.startswith('<tr class="to-sort to-fix"') or song.startswith('<tr class="to-fix"')
    assert 'class="guest-missing" title="Guest the artist lacks: E"' in song
    assert 'title="Guest the artist lacks: Earth, Wind, Fire"' in row(text, "03 Boogie.flac")
    assert 'data-feat-kept="/library/track/feat/kept" data-file="02 Duet.flac"' not in text
    assert text.count("data-feat-kept=") == 2
    assert " checked> Keep as it is" not in text
    assert ">Keep the 2 marked titles as they are</button>" in text


def test_a_title_kept_leaves_the_list_without_a_rebuild(d, built):
    assert DETAIL + "2 / 3</span>" in built("/library/feat")
    assert 'Feat. to review <span class="muted">(3)</span>' in page(d, "/library?view=tracks")
    assert keep(d, "03 Boogie.flac").get_json() == {"kept": True}
    assert (d.state / guests.FILE).read_text(encoding="utf-8").splitlines()[-1] == \
        "A; Earth, Wind & Fire — Boogie (feat. Earth, Wind & Fire)"
    listed = page(d, "/library/feat")
    assert DETAIL + "1 / 3</span>" in listed and 'href="/reviews/feat/kept">Answers (1)</a>' in listed
    assert not any(thread.name == "web-build" for thread in threading.enumerate())
    tracks = page(d, "/library?only=feat&view=tracks")
    assert "Song (feat. E)" in tracks and "Boogie" not in tracks
    assert 'Feat. to review <span class="muted">(2)</span>' in page(d, "/library?view=tracks")
    text = album(d)
    boogie = row(text, "03 Boogie.flac")
    assert "to-fix" not in boogie and "guest-missing" not in boogie and " checked> Keep as it is" in boogie
    assert ">Keep the marked title as it is</button>" in text
    assert keep(d, "03 Boogie.flac", "0").get_json() == {"kept": False}
    assert DETAIL + "2 / 3</span>" in page(d, "/library/feat")


def test_the_album_button_keeps_its_marked_titles_then_opens_the_next_album(d, built):
    built("/library/feat")
    form = {"csrf": d.token, "folder": "A/One"}
    response = d.client.post("/library/album/feat/kept", data={**form, "list": "feat", "at": "0"})
    assert response.location.split("&done=")[0].endswith("/library/album?folder=C/Two&list=feat&at=0")
    kept = [("A", "Song (feat. E)"), ("A; Earth, Wind & Fire", "Boogie (feat. Earth, Wind & Fire)")]
    assert guests.entries(d.state) == kept
    shown = page(d, response.location)
    assert "Recorded:" in shown and "2 titles kept as they are" in shown
    done = html.unescape(re.search(r'name="done" value="([^"]+)"', shown)[1])
    undone = d.client.post("/library/album/answer/undo", data={"csrf": d.token, "done": done})
    assert undone.location.endswith("/library/album?folder=A/One&list=feat&at=0")
    assert not guests.entries(d.state)
    d.client.post("/library/album/feat/kept", data={**form, "list": "feat", "at": "0"})
    assert guests.entries(d.state) == kept
    listed = page(d, "/library/feat")
    assert "folder=A/One" not in listed and "folder=C/Two" in listed
    text = album(d, list="feat", at=0)
    assert "to-fix" not in text and "data-feat-left hidden" in text
    response = d.client.post("/library/album/feat/kept", data={"csrf": d.token, "folder": "C/Two"})
    assert response.location.split("&done=")[0].endswith("/library/album?folder=C/Two")
    assert "Every guest a title names is in its artist tag, or kept as it is." in page(d, "/library/feat")


def test_later_turns_into_next_once_every_title_is_kept(d, built):
    built("/library/feat")
    text = page(d, "/library/album?folder=C/Two&list=feat&at=1")
    assert 'data-sorted-out="Next"\n                data-list="feat"><span data-label>Later</span>' in text


def test_the_reviews_card_and_the_file_of_the_tracks_kept(d, built):
    card = built("/reviews")
    card = card[card.index("Guests in the title only</h2>"):]
    assert 'href="/reviews/feat/kept">Answers (0)</a>' in card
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
    response = d.client.post("/library/album/feat/kept", data={"csrf": d.token, "folder": folder + "/x"})
    assert response.status_code == 404 and not (d.state / guests.FILE).exists()
