"""Lyrics on the dashboard: each track's lyrics on its album's page, edited and previewed with the
album's form, looked up online one track at a time, marked awaited; the tracks without lyrics."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import html
import re
import threading

import pytest

from music_librarian import scan
from music_librarian.enrich import lyrics as enrich_lyrics
from music_librarian.core.log import Log
from music_librarian.lyrics import awaited
from music_librarian.media import fields, tags

EN = {"Accept-Language": "en"}
DETAIL = '<span class="work-detail muted">'


@pytest.fixture
def lib(tmp_path, make_track):
    make_track = partial(make_track, disc=1, disctotal=1)   # every album holds its number of discs
    root = tmp_path / "Music"
    for n in (1, 2, 3):
        make_track(root / f"Beyonce/4/0{n} T{n}.m4a", title=f"T{n}", artist="Beyonce",
                   albumartist="Beyonce", album="4", track=n)
    tags.write_lyrics(root / "Beyonce/4/01 T1.m4a", "la la")
    scan.run(root, tmp_path / "state", Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def album_form(d, **changes):
    """The album page's form as a browser would post it, the lyrics boxes included."""
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    form = {"csrf": d.token, "folder": "Beyonce/4"}
    for tag_, name, value in re.findall(r'(<input[^>]* name="([^"]+)" value="([^"]*)"[^>]*>)', page):
        if 'type="checkbox"' not in tag_ or " checked" in tag_:
            form[name] = html.unescape(value)
    for name, value in re.findall(r'<textarea name="([^"]+)"[^>]*>([^<]*)</textarea>', page):
        form[name] = html.unescape(value)
    form["seen"] = html.unescape(re.search(r'name="seen" value="([^"]*)"', page)[1])
    form.update(changes)
    return form


def preview(d, **changes):
    return d.client.post("/library/album", data=album_form(d, **changes), headers=EN).get_data(as_text=True)


def apply(d, **changes):
    """Apply the form's changes, then return the album's page following the pass."""
    following = d.client.post("/library/album", data=album_form(d, apply="1", **changes)).location
    d.requests.tick(Log())
    return d.client.get(following, headers=EN).get_data(as_text=True)


def test_album_page_shows_each_track_s_lyrics(d):
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'data-lyrics-toggle="lyrics-0"' in page and 'title="See and edit the lyrics">yes</button>' in page
    box = '<textarea name="t{}.lyrics" class="lyrics" rows="8" aria-label="Lyrics · {}">{}</textarea>'
    assert box.format(0, "01 T1.m4a", "la la") in page and box.format(1, "02 T2.m4a", "") in page
    assert page.count("> Not available yet, keep looking</label>") == 2
    assert page.count(">Look up online</button>") == 3
    assert "data-open" not in page and "Look up the album" not in page


def test_each_track_folds_behind_its_details_button(d):
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert page.count('data-track-more aria-expanded="true"') == 3
    assert page.count('aria-label="Track details" title="Track details" hidden>') == 3


def test_untouched_lyrics_ask_nothing(d):
    response = d.client.post("/library/album", data=album_form(d, **{"t0.lyrics": "la la\r\n\r\n"}))
    assert response.location.endswith("unchanged=1") and d.requests.pending() == []


def test_lyrics_previewed_applied_then_undone(d, lib):
    track = lib / "Beyonce/4/01 T1.m4a"
    page = preview(d, **{"t0.lyrics": "la la\r\nlo lo  \r\n"})
    assert "<del>1 line</del> → <ins>2 lines</ins>" in page and "· 01 T1.m4a" in page
    assert 'id="lyrics-0" data-lyrics-row data-open' in page and 'id="lyrics-1" data-lyrics-row>' in page
    assert tags.read_lyrics(track) == "la la"
    page = apply(d, **{"t0.lyrics": "la la\r\nlo lo  \r\n"})
    assert tags.read_lyrics(track) == "la la\nlo lo"
    assert "Applied</h2>" in page and ">la la\nlo lo</textarea>" in page
    journal = re.search(r'name="journal" value="([^"]+)"', page)[1]
    d.client.post("/passes", data={"csrf": d.token, "command": "undo", "journal": journal, "apply": "1"})
    d.requests.tick(Log())
    assert tags.read_lyrics(track) == "la la"


def test_lyrics_emptied_are_removed(d, lib):
    track = lib / "Beyonce/4/01 T1.m4a"
    assert "<del>1 line</del> → <ins>(none)</ins>" in preview(d, **{"t0.lyrics": ""})
    apply(d, **{"t0.lyrics": ""})
    assert fields.lyrics(track) == []


def test_lyrics_changed_meanwhile_refused(d, lib):
    form = album_form(d, **{"t0.lyrics": "new"})
    tags.write_lyrics(lib / "Beyonce/4/01 T1.m4a", "other")
    page = d.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert 'REFUSED  (lyrics changed since: &#34;1 line&#34;)' in page
    assert tags.read_lyrics(lib / "Beyonce/4/01 T1.m4a") == "other"


def test_track_marked_instrumental(d, lib):
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'name="t1.instrumental" value="1" data-instrumental="[Instrumental]" data-target="t1.lyrics">' \
        in page
    assert "<del>(none)</del> → <ins>instrumental</ins>" in preview(d, **{"t1.instrumental": "1"})
    page = d.client.post("/library/album", data=album_form(d, **{"t0.lyrics": "a\nb"}),
                         headers={"Accept-Language": "fr"}).get_data(as_text=True)
    assert "<del>1 ligne</del> → <ins>2 lignes</ins>" in page
    apply(d, **{"t1.instrumental": "1", "t1.lyrics": "typed"})
    assert tags.read_lyrics(lib / "Beyonce/4/02 T2.m4a") == "[Instrumental]"
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'data-target="t1.lyrics" checked>' in page
    assert 'title="See and edit the lyrics">instrumental</button>' in page
    response = d.client.post("/library/album", data=album_form(d, **{"t1.instrumental": "1"}))
    assert response.location.endswith("unchanged=1")


@pytest.fixture
def providers(monkeypatch):
    """The providers' answer to the lookups, set by the test; the tracks asked for are kept."""
    asked, answer = [], {}
    monkeypatch.setattr(enrich_lyrics, "fetch_lyrics", lambda **kw: asked.append(kw) or dict(answer))
    return asked, answer


def look_up(d, file="02 T2.m4a", **typed):
    return d.client.post("/library/track/lyrics/lookup", headers=EN,
                         data={"csrf": d.token, "folder": "Beyonce/4", "file": file, **typed})


FOUND = "Found on {}: read them over, then preview."


@pytest.mark.parametrize("answer, text, message", [
    ({"lyrics": "found\ntext", "source": "lrclib"}, "found\ntext", FOUND.format("LRCLIB")),
    ({"synced": "[00:01.00] sung", "source": "netease"}, "sung", FOUND.format("NetEase")),
    ({"instrumental": True, "source": "lrclib"}, "[Instrumental]", "Instrumental according to LRCLIB."),
    ({"source": "none"}, None, "Nothing found."),
    ({"source": "rejected"}, None, "Found, but not for this track: the title, artist or duration differ."),
    ({"source": "unavailable"}, None, "The providers do not answer: try again later."),
])
def test_lookup_of_one_track_writes_nothing(d, lib, providers, answer, text, message):
    asked, providers_answer = providers
    providers_answer.update(answer)
    assert look_up(d).get_json() == {"text": text, "message": message, "anyway": None}
    assert [(a["artist"], a["title"], a["album"]) for a in asked] == [("Beyonce", "T2", "4")]
    assert fields.lyrics(lib / "Beyonce/4/02 T2.m4a") == [] and d.requests.pending() == []


def test_lookup_says_what_it_turned_down(d, providers):
    _, answer = providers
    answer.update(source="rejected", rejected=[
        {"provider": "lrclib", "title": "T2 (Live)", "artist": "Beyonce", "duration": 312,
         "differs": ["duration"]},
        {"provider": "netease", "title": "Other", "artist": None, "duration": None,
         "differs": ["title", "artist", "duration"], "synced": "[00:01.00] sung"}])
    found = look_up(d).get_json()
    assert found["text"] is None and found["anyway"] == {
        "text": "sung", "label": "Take NetEase's all the same",
        "message": "Taken from NetEase despite the difference: read them over, then preview."}
    assert found["message"] == (
        "Found, but not for this track: LRCLIB has “T2 (Live)” by Beyonce, length 5:12 instead of 0:00;"
        " NetEase has “Other” by ?, another title, another artist, length unknown.")


def test_lookup_uses_what_the_form_holds(d, lib, providers):
    asked, answer = providers
    answer.update(source="none")
    look_up(d, artist="Beyonce; Jay-Z", title="Typed", album="")
    assert [(a["artist"], a["title"], a["album"]) for a in asked] == [("Beyonce", "Typed", "4")]
    assert tags.read_snapshot(lib / "Beyonce/4/02 T2.m4a")["tags"]["title"] == ["T2"]
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'data-target="t1.lyrics"\n                                    data-track="t1"' in page


@pytest.mark.parametrize("folder, file", [("Beyonce/4", "../4/01 T1.m4a"), ("../", "x"),
                                          ("Beyonce/4", "9.m4a")])
def test_lookup_of_a_track_outside_the_library(d, providers, folder, file):
    response = d.client.post("/library/track/lyrics/lookup",
                             data={"csrf": d.token, "folder": folder, "file": file})
    assert response.status_code == 404 and providers[0] == []


def test_tracks_without_lyrics(d):
    library_page = d.client.get("/library", headers=EN).get_data(as_text=True)
    assert 'href="/library?c=lyrics:no">Without lyrics <span class="muted">(1)</span></a>' in library_page
    page = d.client.get("/library/lyrics", headers=EN).get_data(as_text=True)
    assert "/library/album?folder=Beyonce/4" in page and DETAIL + '2 / 3</span>' in page
    assert 'href="/reviews/lyrics/awaited">Answers (0)</a>' in page
    assert tile(d) == 2


def settled(d, address):
    """The page at `address`, once the builds under way and those its requests start have ended."""
    for _ in range(2):
        d.client.get(address, headers=EN)
        for thread in threading.enumerate():
            if thread.name == "web-build":
                thread.join()
    return d.client.get(address, headers=EN).get_data(as_text=True)


def tile(d):
    """The overview's count of the tracks without lyrics, None when it has no tile."""
    home = settled(d, "/")
    found = re.search(r'data-check="lyrics" href="/library/lyrics">\s*'
                      r'<span class="what"><b>(\d+)</b> without lyrics</span>', home)
    return int(found[1]) if found else None


def mark(d, file, wanted="1"):
    return d.client.post("/library/track/lyrics/awaited",
                         data={"csrf": d.token, "folder": "Beyonce/4", "file": file, "awaited": wanted})


def test_tracks_to_sort_out_stand_out(d):
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert page.count('<tr class="to-sort" data-row=') == 2
    assert page.count('lyrics">to sort out</button>') == 2
    assert "data-open" not in page
    settled(d, "/library/lyrics")
    page = d.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN).get_data(as_text=True)
    assert 'id="lyrics-0" data-lyrics-row>' in page                     # it has lyrics
    assert 'id="lyrics-1" data-lyrics-row data-open>' in page
    assert 'id="lyrics-2" data-lyrics-row data-open>' in page
    mark(d, "02 T2.m4a")
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert page.count('<tr class="to-sort" data-row=') == 1


def test_track_marked_awaited(d):
    assert mark(d, "02 T2.m4a").get_json() == {"awaited": True}
    assert (d.state / awaited.FILE).read_text(encoding="utf-8").splitlines()[-1] == "Beyonce — T2 — 4 — 0:00"
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'data-file="02 T2.m4a"' in page and 'title="See and edit the lyrics">awaited</button>' in page
    assert re.search(r'data-file="02 T2.m4a"[^>]* checked>', page)
    assert "every track without lyrics" not in page                       # a box per track only
    assert tile(d) == 1
    lyrics_page = settled(d, "/library/lyrics")
    assert DETAIL + '1 / 3</span>' in lyrics_page and "Answers (1)" in lyrics_page
    tracks = d.client.get("/library?c=awaited:yes&view=tracks", headers=EN).get_data(as_text=True)
    assert "T2" in tracks and "T3" not in tracks
    assert "Lyrics awaited <span" not in settled(d, "/library")            # a condition, not a filter
    assert mark(d, "02 T2.m4a", "0").get_json() == {"awaited": False}
    assert tile(d) == 2


def test_album_marked_awaited_leaves_the_review(d):
    for name in ("02 T2.m4a", "03 T3.m4a"):
        assert mark(d, name).get_json() == {"awaited": True}
    assert tile(d) is None
    gone = d.client.post("/library/album/awaited", data={"csrf": d.token, "folder": "Beyonce/4"})
    assert gone.status_code == 404
    page = settled(d, "/library/lyrics")
    assert "Every track without lyrics is sorted out." in page and "Answers (2)" in page


def test_tracks_without_lyrics_on_the_reviews_page(d):
    page = settled(d, "/reviews")
    card = page[page.index("Tracks without lyrics</h2>"):]
    assert '<span class="tile-value">2</span> <span>tracks to sort out, across 1 albums</span>' in card
    assert 'href="/library/lyrics">See the list</a>' in card
    assert 'href="/reviews/lyrics/awaited">Answers (0)</a>' in card
    assert '<span class="count" title="Questions awaiting an answer">4</span>' in page   # its year, its type
    mark(d, "02 T2.m4a")
    mark(d, "03 T3.m4a")
    card = settled(d, "/reviews")
    assert "No question left<" in card and "Answers (2)" in card and "list=lyrics" not in card
    rules = d.client.get("/reviews/lyrics/awaited", headers=EN).get_data(as_text=True)
    assert "<tr><td>Beyonce</td><td>T3</td><td>4</td><td>0:00</td></tr>" in rules


def test_lyrics_written_no_longer_awaited(d):
    mark(d, "02 T2.m4a")
    apply(d, **{"t1.lyrics": "typed"})
    meta = {"artist": "Beyonce", "title": "T2", "album": "4", "duration": 1}
    assert not awaited.Awaited(d.state).holds(meta)


@pytest.mark.parametrize("folder, file", [("Beyonce/4", "../4/01 T1.m4a"), ("../", "x")])
def test_mark_of_a_track_outside_the_library(d, folder, file):
    response = d.client.post("/library/track/lyrics/awaited",
                             data={"csrf": d.token, "folder": folder, "file": file, "awaited": "1"})
    assert response.status_code == 404 and not (d.state / awaited.FILE).exists()


def test_a_mark_shows_without_rebuilding_the_album_list(d):
    settled(d, "/library/lyrics")
    mark(d, "02 T2.m4a")
    page = d.client.get("/library/lyrics", headers=EN).get_data(as_text=True)
    assert DETAIL + '1 / 3</span>' in page and "Answers (1)" in page
    assert not any(thread.name == "web-build" for thread in threading.enumerate())


def test_the_only_album_put_off_leads_back_to_the_list(d):
    settled(d, "/library/lyrics")
    response = d.client.post("/library/album/later", data={"csrf": d.token, "folder": "Beyonce/4", "at": "0"})
    assert response.location.endswith("/library/lyrics")


def test_an_album_whose_page_has_nothing_to_sort_out_leaves_the_list_at_once(d, lib):
    settled(d, "/library/lyrics")
    for name in ("02 T2.m4a", "03 T3.m4a"):
        tags.write_lyrics(lib / "Beyonce/4" / name, "[Instrumental]")       # the album list not built again
    page = d.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN).get_data(as_text=True)
    assert "<span data-label>Later</span>" not in page and "Albums left: 0" in page
    assert 'class="to-sort"' not in page


def test_an_album_found_sorted_out_leaves_the_counts_before_the_list_is_built_again(d, lib):
    settled(d, "/library/lyrics")
    for name in ("02 T2.m4a", "03 T3.m4a"):
        tags.write_lyrics(lib / "Beyonce/4" / name, "[Instrumental]")
    d.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN)
    page = d.client.get("/library/lyrics", headers=EN).get_data(as_text=True)
    assert "Every track without lyrics is sorted out." in page
    tags.clear_lyrics(lib / "Beyonce/4/03 T3.m4a")
    d.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN)
    assert DETAIL + '2 / 3</span>' in d.client.get("/library/lyrics", headers=EN).get_data(as_text=True)
