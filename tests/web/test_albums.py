"""The library's pages in the dashboard (web/albums.py): the albums, an album's page, its edits and cover."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import html
import io
import json
import os
import re
import struct
import time
from pathlib import Path

import pytest
from PIL import Image

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.media import artwork, fields, tags
from music_librarian.web import app as web
from music_librarian.web import albums, library, passes, thumbs

EN = {"Accept-Language": "en"}
ICONS = f"/static/icons.svg?v={web.static_stamp(Path(web.__file__).parent / 'static', 'icons.svg')}"
BACK = f'<svg class="icon" aria-hidden="true" focusable="false"><use href="{ICONS}#back"></use></svg>'
PREVIOUS = BACK.replace("#back", "#previous")
NEXT = (f'<svg class="icon icon-after" aria-hidden="true" focusable="false">'
        f'<use href="{ICONS}#next"></use></svg>')
JPEG = b"\xff\xd8\xff\xe0" + b"cover" * 10 + b"\xff\xd9"


def album_form(d, folder, **changes):
    """The album page's form as a browser would post it, with `changes` ({input name: value})."""
    page = d.client.get(f"/library/album?folder={folder}", headers=EN).get_data(as_text=True)
    form = {"csrf": d.token, "folder": folder}
    for tag, name, value in re.findall(r'(<input[^>]* name="([^"]+)" value="([^"]*)"[^>]*>)', page):
        if ('type="checkbox"' not in tag or " checked" in tag) and ".album." not in name:   # as a browser
            form[name] = value                                                            # sends them
    form["seen"] = html.unescape(re.search(r'name="seen" value="([^"]*)"', page)[1])
    form["album.compilation"] = re.search(r'<option value="([^"]*)"[^>]* selected', page)[1]
    kind = re.search(r'<select name="album.releasetype"[^>]*>.*?<option value="([^"]*)"[^>]* selected', page,
                     re.S)
    form["album.releasetype"] = kind[1]
    form.update(changes)
    return form


def test_library_page_names_the_discs(lib, tmp_path, make_track, serve):
    for disc in (1, 2):
        make_track(lib / f"Pink Floyd/The Wall/{disc}-01 T.m4a", title="T", artist="Pink Floyd",
                   albumartist="Pink Floyd", album="The Wall", track=1, disc=disc, disctotal=2)
    scan.run(lib, tmp_path / "state", Log())
    page = serve(lib, tmp_path / "state", tmp_path / "Inbox").client.get("/library", headers=EN)
    page = page.get_data(as_text=True)
    corner = ('<span class="track-count" title="2 discs, 2 tracks" aria-label="2 discs, 2 tracks">'
              '2 CD · 2</span>')
    assert corner in page
    assert '<span class="track-count" title="2 tracks" aria-label="2 tracks">2</span>' in page   # one disc


def test_library_page(dashboard):
    page = dashboard.client.get("/library", headers=EN).get_data(as_text=True)
    assert '<a href="/library" aria-current="true">All <span class="muted">(2)</span>' in page
    assert "Albums: " not in page and "/library/album?folder=Beyonce/4" in page
    switch = '<a href="/library" aria-current="true">Albums</a><a href="/library?view=tracks">Tracks</a>'
    assert switch in page
    assert '<span class="track-count" title="2 tracks" aria-label="2 tracks">2</span>' in page
    hits = page[page.index("folder=Compilations/Hits"):]
    assert '<span class="muted">Beyonce</span>' in page
    assert 'class="muted compilation">Compilation</span>' not in hits         # one track only flagged
    assert "Tracks: " not in page
    page = dashboard.client.get("/library?q=hits", headers=EN).get_data(as_text=True)
    assert 'aria-current="true">All <span class="muted">(1)</span>' in page and "Beyonce/4" not in page
    assert 'href="/library?q=hits&amp;view=tracks">Tracks</a>' in page
    assert "No album matches" in dashboard.client.get("/library?q=zz", headers=EN).get_data(as_text=True)


def test_library_pages(dashboard, monkeypatch):
    monkeypatch.setattr(library, "PAGE", 1)
    page = dashboard.client.get("/library?page=2", headers=EN).get_data(as_text=True)
    assert "Compilations/Hits" in page and 'value="2" min="1" max="2"' in page
    assert "Previous" in page and "Next" not in page


def test_library_before_any_scan(tmp_path):
    ctx = web.Context(root=tmp_path / "Music", inbox=tmp_path, state_dir=tmp_path / "state")
    page = web.create_app(ctx).test_client().get("/library", headers=EN).get_data(as_text=True)
    assert "The metadata cache is empty" in page


def test_album_page(dashboard):
    page = dashboard.client.get("/library/album?folder=Compilations/Hits", headers=EN).get_data(as_text=True)
    assert 'name="album.album" value="Hits"' in page
    assert 'name="album.albumartist" value=""' in page
    assert 'name="t1.artist" value="Moby"' in page
    assert '<option value="" selected>various values</option>' in page        # one flagged, one not
    assert "Preview the changes" in page and '<code class="muted" title="01 One.flac">FLAC</code>' in page
    assert f'href="/library">{BACK}Library</a>' in page
    assert '<table class="tracks" id="tracks">' in page                       # no disc, composer nor grouping
    assert 'title="Disc, Composer, Grouping" hidden>More columns</button>' in page
    assert '<th class="t-length">Duration</th>' in page and 'data-label="Duration">0:00</td>' in page
    assert '<p class="muted">2 tracks · 0 s</p>' in page
    sizes = re.sub(r"\s+", " ", page.split('class="muted cover-sizes">')[1].split("</p>")[0])
    assert sizes == ("folder.jpg: none <br>Embedded: size unknown · 1 track "
                     "<br>Embedded: none · 1 track")


def test_album_fields_marked_with_why(dashboard, lib):
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "year", ["2011-06-24"])
    fields.write(lib / "Beyonce/4/02 Best Thing.m4a", "year", ["2012"])
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "genre", ["R&B"])
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert re.search(r'name="album.year" value=""\s*class="marked" title="The tracks do not all hold', page)
    assert re.search(r'name="album.genre" value=""\s*class="marked" title="The tracks do not all', page)
    tag = lambda name: re.search(rf'<input name="album.{name}"[^>]*>', page)[0]
    assert "marked" not in tag("album") and 'class="number"' in tag("disctotal")    # held alike
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "year", ["2011-06-24"])
    fields.write(lib / "Beyonce/4/02 Best Thing.m4a", "year", ["2011-06-24"])
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert re.search(r'name="album.year" value="2011-06-24"\s*class="marked" title="A year alone', page)


@pytest.mark.parametrize("held, marks", [
    ({}, {"year": "missing", "genre": "missing", "releasetype": "missing"}),
    ({"year": "2011", "genre": "Pop", "releasetype": "ep"}, {}),
    ({"year": "11", "genre": "Pop", "releasetype": "ep"}, {"year": "format"}),
])
def test_album_marks(held, marks):
    values = dict.fromkeys(("albumartist", "album", "year", "genre", "disc", "disctotal", "compilation",
                            "releasetype"), [])
    values.update(albumartist=["A"], album=["B"], disc=["1"], disctotal=["1"])
    values.update({k: [v] for k, v in held.items()})
    assert albums.album_marks([("01.m4a", values), ("02.m4a", values)]) == marks


def test_spread_of_the_album_fields_whose_tracks_differ(lib, make_track):
    make_track(lib / "Beyonce/4/03 Bonus.m4a", title="Bonus", artist="Beyonce", album="4", track=3,
               disc=1, disctotal=1)
    spread = library.spread(library.tracks_of(lib / "Beyonce/4"))
    assert spread == {"albumartist": [("Beyonce", [(0, "Run the World"), (1, "Best Thing")]),
                                      ("", [(2, "Bonus")])]}


def test_album_page_shows_which_tracks_hold_each_value(dashboard, lib, make_track, tmp_path):
    make_track(lib / "Beyonce/4/03 Bonus.m4a", title="Bonus", artist="Beyonce", album="4", track=3,
               disc=1, disctotal=1)
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'aria-label="Values of the field Album artist"' in page
    assert re.search(r'data-spread="album.albumartist" data-value="Beyonce"\s+data-rows="0 1"', page)
    assert re.search(r'data-value=""\s+data-rows="2"\s+title="Highlight its tracks">\(none\)</button>'
                     r'\s+<span class="muted">· Bonus</span>', page)
    assert ' data-row="2">' in page and page.count('class="spread"') == 1


def test_compilation_spread_by_yes_and_no(dashboard):
    page = dashboard.client.get("/library/album?folder=Compilations/Hits", headers=EN).get_data(as_text=True)
    assert re.search(r'data-spread="album.compilation" data-value="1"[^>]*>yes</button>\s+'
                     r'<span class="muted">· One</span>', page)


def test_disc_numbers_shown_for_several_discs(dashboard, lib, make_track, tmp_path):
    make_track(lib / "Beyonce/4/03 Bonus.m4a", title="Bonus", artist="Beyonce", albumartist="Beyonce",
               album="4", track=1, disc=2, disctotal=2)
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert '<table class="tracks discs composers" id="tracks">' in page
    assert 'name="t2.disc" value="2"' in page
    assert "Disc 1" in page and 'name="d2.discsubtitle" value=""' in page
    assert 'title="Grouping" hidden>More columns</button>' in page   # no track has a grouping


def test_disc_numbers_shown_while_one_is_missing(dashboard, lib, make_track, tmp_path):
    page = lambda: dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert '<table class="tracks composers" id="tracks">' in page()        # one disc, each track numbered 1
    make_track(lib / "Beyonce/4/03 Bonus.m4a", title="Bonus", artist="Beyonce", albumartist="Beyonce",
               album="4", track=3)
    scan.run(lib, tmp_path / "state", Log())
    assert '<table class="tracks discs composers" id="tracks">' in page()
    assert 'name="t2.disc" value=""' in page()


def test_disc_name_once_per_disc(dashboard, lib, tmp_path):
    for name in ("01 Run the World", "02 Best Thing"):
        fields.write(lib / f"Beyonce/4/{name}.m4a", "discsubtitle", ["Deluxe"])
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "grouping", ["Bonus"])
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert page.count('class="disc-row"') == 1 and 'name="d1.discsubtitle" value="Deluxe"' in page
    assert '<th class="t-grouping">Grouping</th>' in page and 'name="t0.grouping" value="Bonus"' in page
    assert '<table class="tracks discs composers groupings" id="tracks">' in page
    assert "data-shows-columns" not in page


def test_grouping_shown_without_the_discs(dashboard, lib, tmp_path):
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "grouping", ["Bonus"])
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert '<table class="tracks composers groupings" id="tracks">' in page
    assert 'title="Disc" hidden>More columns</button>' in page
    assert 'colspan="9" data-full-row' in page


def test_disc_name_mixed_on_a_disc(dashboard, lib, tmp_path):
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "discsubtitle", ["Deluxe"])
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert re.search(r'name="d1.discsubtitle" value=""\s+placeholder="various values"', page)
    response = dashboard.client.post("/library/album", data=album_form(dashboard, "Beyonce/4"))
    assert response.location.endswith("unchanged=1")


def test_disc_name_edits_every_track_of_its_disc(dashboard, lib, make_track, tmp_path):
    make_track(lib / "Beyonce/4/03 Bonus.m4a", title="Bonus", artist="Beyonce", albumartist="Beyonce",
               album="4", track=1, disc=2, disctotal=2)
    scan.run(lib, tmp_path / "state", Log())
    form = album_form(dashboard, "Beyonce/4", **{"d1.discsubtitle": "Jupiter", "apply": "1"})
    dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    assert asked.options["edits"] == [["Beyonce/4/01 Run the World.m4a", "discsubtitle", "Jupiter", []],
                                      ["Beyonce/4/02 Best Thing.m4a", "discsubtitle", "Jupiter", []]]


@pytest.mark.parametrize("folder", ["../", "Beyonce/9", "Beyonce/4/01 Run the World.m4a"])
def test_album_not_in_the_library(dashboard, folder):
    response = dashboard.client.get(f"/library/album?folder={folder}", headers=EN)
    assert response.status_code == 404 and "no longer in the library" in response.get_data(as_text=True)


def test_track_album_fields_edit_that_track_alone(dashboard):
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'data-track-album="album-1"' in page and 'name="t1.album.album" value="4"' in page
    shown = re.findall(r'name="t1\.album\.(\w+)" value="([^"]*)"', page)
    own = {f"t1.album.{name}": value for name, value in shown}
    own.update({"t1.album.compilation": "0", "t1.album.album": "B'Day", "t1.album.year": "2006"})
    form = album_form(dashboard, "Beyonce/4", **own, **{"album.year": "2012"})
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert "<del>4</del> → <ins>B&#39;Day</ins>" in page and "02 Best Thing.m4a" in page
    assert "<ins>2012</ins>" in page and "<ins>2006</ins>" in page
    dashboard.client.post("/library/album", data={**form, "apply": "1"})
    [asked] = dashboard.requests.pending()
    assert sorted(e[:3] for e in asked.options["edits"]) == [
        ["Beyonce/4/01 Run the World.m4a", "year", "2012"],
        ["Beyonce/4/02 Best Thing.m4a", "album", "B'Day"],
        ["Beyonce/4/02 Best Thing.m4a", "year", "2006"]]


def test_untouched_form_asks_nothing(dashboard):
    response = dashboard.client.post("/library/album", data=album_form(dashboard, "Beyonce/4"))
    assert response.location.endswith("unchanged=1") and dashboard.requests.pending() == []


def test_album_field_edits_every_track(dashboard):
    form = album_form(dashboard, "Beyonce/4",
                      **{"album.albumartist": "Beyoncé", "t1.title": "Best Thing I Never Had", "apply": "1"})
    response = dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    assert response.location == f"/library/album?folder=Beyonce/4&request={asked.id}"
    assert (asked.command, asked.apply) == ("tag", True)
    assert asked.options["edits"] == [
        ["Beyonce/4/01 Run the World.m4a", "albumartist", "Beyoncé", ["Beyonce"]],
        ["Beyonce/4/02 Best Thing.m4a", "albumartist", "Beyoncé", ["Beyonce"]],
        ["Beyonce/4/02 Best Thing.m4a", "title", "Best Thing I Never Had", ["Best Thing"]],
    ]


def test_release_type_chosen_for_every_track(dashboard):
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert "Release type" in page and '<option value="" selected>Not set</option>' in page
    assert '<option value="ep">EP</option>' in page
    form = album_form(dashboard, "Beyonce/4", **{"album.releasetype": "ep", "apply": "1"})
    dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    assert asked.options["edits"] == [
        ["Beyonce/4/01 Run the World.m4a", "releasetype", "ep", []],
        ["Beyonce/4/02 Best Thing.m4a", "releasetype", "ep", []],
    ]


def test_release_type_mixed_then_kept_unless_chosen(dashboard, lib, tmp_path):
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "releasetype", ["album; live"])
    scan.run(lib, tmp_path / "state", Log())
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert '<option value="" selected>various values</option>' in page
    assert '<option value="album; live">album; live (outside the list)</option>' in page
    form = album_form(dashboard, "Beyonce/4", **{"t0.title": "Run", "apply": "1"})
    dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    assert [e[1] for e in asked.options["edits"]] == ["title"]


@pytest.mark.parametrize("name", ["../../Compilations/Hits/01 One.flac", "03 Missing.m4a", 3])
def test_edit_of_a_track_not_in_the_album_refused(dashboard, name):
    form = album_form(dashboard, "Beyonce/4", **{"t0.title": "Other"})
    seen = json.loads(form["seen"])
    seen["tracks"][0][0] = name
    form["seen"] = json.dumps(seen)
    assert dashboard.client.post("/library/album", data=form).status_code == 400
    assert dashboard.requests.pending() == []


def test_mixed_values_left_alone_unless_set(dashboard):
    form = album_form(dashboard, "Compilations/Hits", **{"t0.track": "01"})
    assert dashboard.client.post("/library/album", data=form).location.endswith("unchanged=1")
    form = album_form(dashboard, "Compilations/Hits", **{"album.compilation": "0", "apply": "1"})
    dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    assert [(e[1], e[2], e[3]) for e in asked.options["edits"]] == [("compilation", "0", ["1"]),
                                                                    ("compilation", "0", [])]


def test_bad_value_refused_on_the_album_page_as_typed(dashboard):
    form = album_form(dashboard, "Beyonce/4", **{"t0.track": "first", "t1.title": "Typed"})
    response = dashboard.client.post("/library/album", data=form, headers=EN)
    page = response.get_data(as_text=True)
    assert response.status_code == 400 and "Value refused" in page
    assert 'name="t0.track" value="first"' in page and 'name="t1.title" value="Typed"' in page
    assert dashboard.requests.pending() == []


def test_covers(dashboard):
    response = dashboard.client.get("/library/cover?folder=Beyonce/4")
    assert (response.mimetype, response.data) == ("image/jpeg", JPEG)
    assert dashboard.client.get("/library/cover?folder=Compilations/Hits").data == JPEG   # embedded
    assert dashboard.client.get("/library/cover?folder=../").status_code == 404


def test_thumbnail_of_a_cover(dashboard, lib):
    big = io.BytesIO()
    Image.new("RGB", (1000, 1000)).save(big, "JPEG")
    (lib / "Beyonce/4/folder.jpg").write_bytes(big.getvalue())
    response = dashboard.client.get("/library/thumb?folder=Beyonce/4")
    assert (response.mimetype, artwork.image_size(response.data)) == ("image/jpeg", ("jpeg", 400, 400))
    assert dashboard.client.get("/library/thumb?folder=Compilations/Hits").data == JPEG   # unreadable, as is
    page = dashboard.client.get("/library").get_data(as_text=True)
    assert 'src="/library/thumb?folder=Beyonce/4&amp;v=' in page


def test_cover_kept_by_the_browser_while_its_folder_jpg_stays(dashboard, lib):
    url = f"?folder=Beyonce/4&v={thumbs.cover_version(lib, 'Beyonce/4')}"
    for route in ("/library/cover", "/library/thumb"):
        assert dashboard.client.get(route + url).headers["Cache-Control"] == "max-age=31536000, immutable"
        assert dashboard.client.get(route + "?folder=Beyonce/4&v=1").headers["Cache-Control"] == "max-age=300"
    embedded = f"/library/cover?folder=Compilations/Hits&v={thumbs.cover_version(lib, 'Compilations/Hits')}"
    assert dashboard.client.get(embedded).headers["Cache-Control"] == "max-age=300"


def test_cover_named_in_any_case(dashboard, lib):
    (lib / "Beyonce/4/folder.jpg").rename(lib / "Beyonce/4/Folder.JPG")
    assert dashboard.client.get("/library/cover?folder=Beyonce/4").data == JPEG


def test_placeholder_without_a_cover(dashboard, lib):
    (lib / "Bare").mkdir()
    response = dashboard.client.get("/library/cover?folder=Bare")
    assert response.status_code == 200 and response.mimetype == "image/svg+xml"


def test_edit_previewed_on_the_album_page(dashboard, lib):
    form = album_form(dashboard, "Beyonce/4", **{"album.albumartist": "Beyoncé", "t1.title": "Best"})
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert "To apply" in page and dashboard.requests.pending() == []
    assert "<del>Beyonce</del> → <ins>Beyoncé</ins>" in page and "· 2 tracks" in page
    assert "<del>Best Thing</del> → <ins>Best</ins>" in page and "· 02 Best Thing.m4a" in page
    assert "<del>Beyonce/4</del> → <ins>Beyoncé/4</ins>" in page
    assert 'name="album.albumartist" value="Beyoncé"' in page                  # as typed
    assert 'form="album-form" name="apply" value="1"' in page
    assert fields.read(lib / "Beyonce/4/01 Run the World.m4a")["albumartist"] == ["Beyonce"]
    assert not (dashboard.state / "journal").exists()


def test_edit_applied_then_undone_from_the_album_page(dashboard, lib, settled):
    form = album_form(dashboard, "Beyonce/4", **{"album.albumartist": "Beyoncé", "album.year": "2011",
                                                 "apply": "1"})
    following = dashboard.client.post("/library/album", data=form).location
    [asked] = dashboard.requests.pending()
    page = dashboard.client.get(following, headers=EN).get_data(as_text=True)
    assert "Queued: starts" in page and f'data-follow="/requests/{asked.id}.json?folder=Beyonce/4"' in page
    assert dashboard.client.get(f"/requests/{asked.id}.json?folder=Beyonce/4").get_json() == \
        {"done": False, "progress": None}

    dashboard.requests.tick(Log())
    state = dashboard.client.get(f"/requests/{asked.id}.json?folder=Beyonce/4").get_json()
    assert state == {"done": True, "album": f"/library/album?folder=Beyonc%C3%A9/4&request={asked.id}"}
    page = dashboard.client.get(state["album"], headers=EN).get_data(as_text=True)
    assert "Applied</h2>" in page and ">Undo</button>" in page and "see the details" in page
    assert 'class="panel-close" href="/library/album?folder=Beyonc%C3%A9/4"' in page          # no request
    moved = lib / "Beyoncé/4/01 Run the World.m4a"
    assert fields.read(moved)["albumartist"] == ["Beyoncé"] and fields.read(moved)["year"] == ["2011"]
    assert (lib / "Beyoncé/4/folder.jpg").exists() and not (lib / "Beyonce").exists()
    albums = settled(lambda: dashboard.client.get("/library", headers=EN)).get_data(as_text=True)
    assert "folder=Beyonc%C3%A9/4" in albums and "folder=Beyonce/4" not in albums

    journal = re.search(r'name="journal" value="([^"]+)"', page)[1]
    asked_undo = {"csrf": dashboard.token, "command": "undo", "journal": journal, "apply": "1",
                  "album": "Beyoncé/4"}
    undo = dashboard.client.post("/passes", data=asked_undo).location
    [undoing] = dashboard.requests.pending()
    assert undo == f"/library/album?folder=Beyonc%C3%A9/4&request={undoing.id}"
    dashboard.requests.tick(Log())
    state = dashboard.client.get(f"/requests/{undoing.id}.json?folder=Beyoncé/4").get_json()
    assert state["album"] == f"/library/album?folder=Beyonce/4&request={undoing.id}"
    assert "Undone</h2>" in dashboard.client.get(state["album"], headers=EN).get_data(as_text=True)
    assert fields.read(lib / "Beyonce/4/01 Run the World.m4a")["albumartist"] == ["Beyonce"]


def test_queued_pass_cancelled_from_the_album_page(dashboard):
    form = album_form(dashboard, "Beyonce/4", **{"album.year": "2011", "apply": "1"})
    dashboard.client.post("/library/album", data=form)
    [asked] = dashboard.requests.pending()
    back = dashboard.client.post(f"/requests/{asked.id}/cancel",
                                 data={"csrf": dashboard.token, "album": "Beyonce/4"}).location
    assert back == f"/library/album?folder=Beyonce/4&request={asked.id}"
    assert "Request cancelled" in dashboard.client.get(back, headers=EN).get_data(as_text=True)



def test_edit_refused_when_the_track_changed_meanwhile(dashboard, lib):
    form = album_form(dashboard, "Beyonce/4", **{"t0.composer": "The-Dream"})
    fields.write(lib / "Beyonce/4/01 Run the World.m4a", "composer", ["Someone Else"])
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert "Nothing to write" in page and "Left alone" in page
    assert "REFUSED  (composer changed since" in page and 'name="apply" value="1"' not in page
    assert fields.read(lib / "Beyonce/4/01 Run the World.m4a")["composer"] == ["Someone Else"]


def test_compilation_named_as_such(dashboard, lib, make_track, tmp_path, settled):
    make_track(lib / "Compilations/Now/01 A.m4a", title="A", artist="Moby", album="Now", track=1,
               compilation=True)
    make_track(lib / "Compilations/Now/02 B.mp3", title="B", artist="U2", album="Now", track=2,
               compilation=True)
    scan.run(lib, tmp_path / "state", Log())
    page = settled(lambda: dashboard.client.get("/library", headers=EN)).get_data(as_text=True)
    start = page.index("folder=Compilations/Now")
    now = page[start:page.index("</li>", start)]
    assert 'class="muted compilation">Compilation</span>' in now and "Moby" not in now
    assert "Compilations/Now" in dashboard.client.get("/library?q=moby", headers=EN).get_data(as_text=True)


def big_jpeg(width, height):
    return b"\xff\xd8\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x11\x00" * 3


def preview(d, **changes):
    return d.client.post("/library/album", headers=EN, data=album_form(d, "Beyonce/4", **changes))


def test_the_cover_opens_its_own_page(dashboard):
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert '<a class="cover-pick" href="/reviews/covers?folder=Beyonce/4" title="Change the cover">' in page
    assert 'type="file"' not in page and "multipart/form-data" not in page


def test_folder_jpg_embedded_from_the_preview(dashboard, lib, settled):
    new = big_jpeg(1000, 1000)
    (lib / "Beyonce/4/folder.jpg").write_bytes(new)
    page = preview(dashboard).get_data(as_text=True)
    kept = re.search(r'<input type="hidden" name="cover" value="([0-9a-f]+\.jpg)">', page)[1]
    assert "<strong>Cover</strong> folder.jpg (1000 × 1000) embedded into 2 tracks" in page
    assert '#apply"></use></svg>Apply</button>' in page
    assert dashboard.requests.pending() == []
    applied = album_form(dashboard, "Beyonce/4", cover=kept, apply="1")
    assert dashboard.client.post("/library/album", data=applied).status_code == 302
    [asked] = dashboard.requests.pending()
    assert (asked.command, asked.apply, asked.options["cover"]) == ("tag", True, ["Beyonce/4", kept])
    dashboard.requests.tick(Log())
    assert (lib / "Beyonce/4/folder.jpg").read_bytes() == new
    assert tags.read_cover(lib / "Beyonce/4/01 Run the World.m4a") == new
    assert "unchanged=1" in preview(dashboard).location
    settled(lambda: dashboard.client.get("/library", headers=EN))


def test_leaving_asks_while_a_preview_is_shown(dashboard):
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'id="album-form">' in page and "data-discards" not in page
    page = preview(dashboard, **{"album.year": "2011"}).get_data(as_text=True)
    assert 'id="album-form" data-unsaved>' in page and '" data-discards>' in page


def test_cover_and_fields_in_one_pass(dashboard, lib):
    (lib / "Beyonce/4/folder.jpg").write_bytes(big_jpeg(500, 500))
    page = preview(dashboard, **{"album.year": "2011"}).get_data(as_text=True)
    kept = re.search(r'name="cover" value="([^"]+)"', page)[1]
    assert "folder.jpg (500 × 500) embedded into 2 tracks" in page and "<ins>2011</ins>" in page
    dashboard.client.post("/library/album", data=album_form(dashboard, "Beyonce/4", cover=kept, apply="1",
                                                            **{"album.year": "2011"}))
    [asked] = dashboard.requests.pending()
    assert len(asked.options["edits"]) == 2 and asked.options["cover"] == ["Beyonce/4", kept]


def test_an_unreadable_folder_jpg_proposes_nothing(dashboard):
    assert "unchanged=1" in preview(dashboard).location


def test_cover_kept_name_checked(dashboard):
    assert "unchanged=1" in dashboard.client.post(
        "/library/album", data=album_form(dashboard, "Beyonce/4", cover="../x.jpg")).location
    assert dashboard.client.get("/library/upload/..%2Fx.jpg").status_code == 404


def test_cover_upload_gone(dashboard, capsys):
    dashboard.requests.submit("tag", {"edits": [], "cover": ["Beyonce/4", "0" * 32 + ".jpg"]}, False)
    dashboard.requests.tick(Log())
    assert "ERROR    the uploaded image is gone" in capsys.readouterr().out


def test_old_uploads_removed(tmp_path):
    old = passes.keep_upload(tmp_path, b"old")
    stale = time.time() - (passes.UPLOAD_DAYS + 1) * 86400
    os.utime(tmp_path / passes.UPLOADS / old, (stale, stale))
    new = passes.keep_upload(tmp_path, b"new")
    assert passes.upload_path(tmp_path, old) is None
    assert passes.upload_path(tmp_path, new).read_bytes() == b"new"
    assert passes.upload_path(tmp_path, "../x.jpg") is None




def test_replaygain_struck_then_removed_with_the_album_form(dashboard, lib):
    one, two = lib / "Beyonce/4/01 Run the World.m4a", lib / "Beyonce/4/02 Best Thing.m4a"
    tags.write_replaygain(one, -7.12, 0.98)
    tags.write_replaygain(two, -5.5, 0.9)
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert 'name="t0.replaygain_delete"' in page and "<span>-7.12 dB</span>" in page
    form = album_form(dashboard, "Beyonce/4", **{"t0.replaygain_delete": "1"})
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert "<del>track gain -7.12 dB</del> → <ins>(none)</ins>" in page
    assert re.search(r'name="t0.replaygain_delete"[^>]* checked>', page)            # still struck
    assert tags.has_replaygain(one)

    dashboard.client.post("/library/album", data={**form, "apply": "1"})
    dashboard.requests.tick(Log())
    assert not tags.has_replaygain(one) and tags.has_replaygain(two)


def test_replaygain_removal_refused_when_it_changed_since_shown(dashboard, lib):
    track = lib / "Beyonce/4/01 Run the World.m4a"
    tags.write_replaygain(track, -7.12, 0.98)
    form = album_form(dashboard, "Beyonce/4", **{"t0.replaygain_delete": "1"})
    tags.write_replaygain(track, -3.0, 0.5)
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert tags.has_replaygain(track) and "REFUSED  (replaygain changed since" in page


def test_no_replaygain_to_strike_without_any(dashboard):
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert "replaygain_delete" not in page


def test_album_opened_from_a_work_list_steps_through_it(dashboard, settled):
    page = settled(lambda: dashboard.client.get("/library/lyrics", headers=EN)).get_data(as_text=True)
    assert 'href="/library/album?folder=Beyonce/4&amp;list=lyrics&amp;at=0"' in page
    assert 'href="/library/album?folder=Compilations/Hits&amp;list=lyrics&amp;at=1"' in page
    first = dashboard.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN)
    page = first.get_data(as_text=True)
    assert f'href="/library/lyrics">{BACK}Tracks without lyrics</a>' in page and "Album 1 of 2" in page
    assert "<span data-label>Later</span>" in page and "Next" + NEXT + "</a>" not in page
    assert PREVIOUS + "Previous" not in page and f"{BACK}Library" not in page
    assert '<input type="hidden" name="list" value="lyrics">' in page          # kept by the album's form
    page = dashboard.client.get("/library/album?folder=Compilations/Hits&list=lyrics&at=1",
                                headers=EN).get_data(as_text=True)
    assert "Album 2 of 2" in page and "Last of the list" not in page
    previous = 'href="/library/album?folder=Beyonce/4&amp;list=lyrics&amp;at=0">' + PREVIOUS + 'Previous</a>'
    assert previous in page


def test_album_put_off_goes_to_the_end_of_the_lyrics_list(dashboard, settled):
    settled(lambda: dashboard.client.get("/library/lyrics", headers=EN))
    page = dashboard.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0",
                                headers=EN).get_data(as_text=True)
    assert 'action="/library/album/later"' in page and "<span data-label>Later</span>" in page
    later = {"csrf": dashboard.token, "folder": "Beyonce/4", "at": "0"}
    response = dashboard.client.post("/library/album/later", data=later)
    assert response.location.endswith("/library/album?folder=Compilations/Hits&list=lyrics&at=0")
    assert "Album 2 of 2" in dashboard.client.get(response.location, headers=EN).get_data(as_text=True)
    page = dashboard.client.get("/library/lyrics", headers=EN).get_data(as_text=True)
    assert page.index("Compilations/Hits") < page.index("Beyonce/4")
    assert 'href="/library/album?folder=Compilations/Hits&amp;list=lyrics&amp;at=0">Review</a>' in page
    assert page.count('<span class="badge">later</span>') == 1
    assert page.index('<span class="badge">later</span>') > page.index("Beyonce/4")
    response = dashboard.client.post("/library/album/later",
                                     data={**later, "folder": "Compilations/Hits", "at": "0"})
    assert response.location.endswith("/library/album?folder=Beyonce/4&list=lyrics&at=0")
    assert "Album 1 of 2" in dashboard.client.get(response.location, headers=EN).get_data(as_text=True)
    response = dashboard.client.post("/library/album/later", data={**later, "at": "1"})
    assert response.location.endswith("/library/album?folder=Compilations/Hits&list=lyrics&at=0")
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert "/library/album/later" not in page


def test_album_sorted_out_steps_on_in_the_lyrics_list(dashboard, settled):
    settled(lambda: dashboard.client.get("/library/lyrics", headers=EN))
    form = {"csrf": dashboard.token, "folder": "Beyonce/4", "list": "lyrics", "at": "0"}
    for name in ("01 Run the World.m4a", "02 Best Thing.m4a"):
        dashboard.client.post("/library/track/lyrics/awaited",
                              data={**form, "file": name, "awaited": "1"})
    page = dashboard.client.get("/library/album?folder=Beyonce/4&list=lyrics&at=0", headers=EN)
    page = page.get_data(as_text=True)
    assert "Albums left: 1" in page and "<span data-label>Later</span>" not in page
    following = 'href="/library/album?folder=Compilations/Hits&amp;list=lyrics&amp;at=0">Next' + NEXT + '</a>'
    assert following in page
    response = dashboard.client.post("/library/album/later", data=form)
    assert response.location.endswith("/library/album?folder=Compilations/Hits&list=lyrics&at=0")
    assert not (dashboard.state / "review-later.json").exists()          # nothing put off


def test_album_no_longer_in_its_work_list_steps_from_where_it_stood(dashboard, settled):
    settled(lambda: dashboard.client.get("/library/repeats"))
    page = dashboard.client.get("/library/album?folder=Beyonce/4&list=repeats&at=0", headers=EN)
    page = page.get_data(as_text=True)
    assert f'href="/library/repeats">{BACK}Repeated values</a>' in page and "Albums left: 0" in page
    assert "Last of the list" in page and "Next" + NEXT not in page
    page = dashboard.client.get("/library/album?folder=Beyonce/4&list=nope", headers=EN)
    page = page.get_data(as_text=True)
    assert f"{BACK}Library" in page and "work-list" not in page


def test_work_list_kept_through_preview_and_apply(dashboard, settled):
    settled(lambda: dashboard.client.get("/library/lyrics"))
    form = album_form(dashboard, "Beyonce/4&list=lyrics&at=0", **{"album.year": "2011"})
    form["folder"] = "Beyonce/4"
    assert (form["list"], form["at"]) == ("lyrics", "0")
    page = dashboard.client.post("/library/album", data=form, headers=EN).get_data(as_text=True)
    assert "To apply" in page and "Album 1 of 2" in page and 'name="list" value="lyrics"' in page
    order = [page.index(f'class="{name}"') for name in ("work-list", "panel panel-preview", "album-head")]
    assert order == sorted(order)                        # the preview between the list's bar and the album
    following = dashboard.client.post("/library/album", data={**form, "apply": "1"}).location
    [asked] = dashboard.requests.pending()
    assert following == f"/library/album?folder=Beyonce/4&request={asked.id}&list=lyrics&at=0"
    page = dashboard.client.get(following, headers=EN).get_data(as_text=True)
    assert f'data-follow="/requests/{asked.id}.json?folder=Beyonce/4&amp;list=lyrics&amp;at=0"' in page
    dashboard.requests.tick(Log())
    state = dashboard.client.get(f"/requests/{asked.id}.json?folder=Beyonce/4&list=lyrics&at=0").get_json()
    assert state["album"] == f"/library/album?folder=Beyonce/4&request={asked.id}&list=lyrics&at=0"


def test_library_sorted_and_filtered(dashboard, settled):
    page = settled(lambda: dashboard.client.get("/library?only=lyrics&sort=title", headers=EN))
    page = page.get_data(as_text=True)
    assert page.index("folder=Beyonce/4") < page.index("folder=Compilations/Hits")
    assert '<option value="title" selected>Album</option>' in page
    assert '<a href="/library?sort=title">All <span class="muted">(2)</span></a>' in page
    assert 'href="/library?c=lyrics:no&amp;sort=title" aria-current="true">Without lyrics' in page
    assert 'href="/library?c=compilation:yes&amp;sort=title">Compilations <span class="muted">(1)' in page
    assert "Repeated values" not in page                                        # keeps no album
    page = dashboard.client.get("/library?c=repeated:yes", headers=EN).get_data(as_text=True)
    assert "No album matches" in page and "<details class=\"advanced\" open>" in page
    assert 'aria-current="true">Repeated values <span class="muted">(0)</span>' in page
    page = dashboard.client.get("/library?sort=nope&only=nope&c=nope:is:x", headers=EN).get_data(as_text=True)
    assert "All <span class=\"muted\">(2)" in page and '<option value="artist" selected>' in page
    assert '<a href="/library" aria-current="true">All' in page


def test_library_searched_field_by_field(dashboard):
    page = dashboard.client.get("/library?c=composer:empty", headers=EN).get_data(as_text=True)
    assert '<p class="muted">Albums: 1</p>' in page and "Beyonce/4" not in page
    assert '<span class="track-count" title="2 of 2 tracks match"' not in page        # every track kept
    assert "Without composer" not in page and "1 condition" in page
    link = "/library/album?folder=Compilations/Hits&amp;list=search&amp;at=0&amp;search=c%3Dcomposer:empty"
    assert f'href="{link}"' in page
    page = dashboard.client.get("/library?c=artist:is:moby", headers=EN).get_data(as_text=True)
    assert 'title="1 of 2 tracks match" aria-label="1 of 2 tracks match">1/2</span>' in page
    page = dashboard.client.get("/library?c=title:contains:THING&c=artist:is:u2&match=any&view=tracks",
                                headers=EN).get_data(as_text=True)
    assert "Tracks: 2" in page and "Best Thing" in page and "<td>U2</td>" in page
    assert "Run the World" not in page
    assert '<option value="any" selected>at least one condition</option>' in page
    assert 'name="v" value="THING"' in page and 'name="v" value="u2"' in page


def test_library_track_list_shows_the_fields_searched(dashboard):
    page = dashboard.client.get("/library?view=tracks&c=composer:filled&c=cover:no&c=format:is:m4a",
                                headers=EN).get_data(as_text=True)
    assert "<th>Composer</th><th>Embedded cover</th><th>Format</th>" in page
    assert '<td class="hit">Terius Nash</td>' in page and '<td class="hit">no</td>' in page
    assert "Tracks: 2" in page and "Hits" not in page.split("<tbody>")[1]
    page = dashboard.client.get("/library?view=tracks&c=composer:is:nobody", headers=EN)
    page = page.get_data(as_text=True)
    assert "No track matches" in page


def test_library_form_rows_read_without_script(dashboard):
    rows = "f=year&k=&o=empty&v=&w=&f=tag&k=ENCODER&o=filled&v=&w=&f=any&k=&o=contains&v=&w="
    page = dashboard.client.get(f"/library?view=tracks&{rows}", headers=EN).get_data(as_text=True)
    assert "Tracks: 2" in page and "<th>encoder</th>" in page and "2 conditions" in page
    assert 'name="k" value="encoder"' in page
    page = dashboard.client.get(f"/library?view=tracks&{rows}&drop=1", headers=EN).get_data(as_text=True)
    assert "Tracks: 4" in page and "1 condition" in page


def test_album_opened_from_a_search_steps_through_it(dashboard, settled):
    settled(lambda: dashboard.client.get("/library"))
    search = "search=c%3Dlyrics:no%26sort%3Dtitle"
    page = dashboard.client.get(f"/library/album?folder=Beyonce/4&list=search&at=0&{search}", headers=EN)
    page = page.get_data(as_text=True)
    assert f'href="/library?c=lyrics:no&amp;sort=title">{BACK}Search</a>' in page and "Album 1 of 2" in page
    following = f"/library/album?folder=Compilations/Hits&amp;list=search&amp;{search}&amp;at=1"
    assert f'href="{following}">Next' in page
    assert '<input type="hidden" name="search" value="c=lyrics:no&amp;sort=title">' in page


def test_library_pages_keep_the_search(dashboard, monkeypatch, settled):
    monkeypatch.setattr(library, "PAGE", 1)
    page = settled(lambda: dashboard.client.get("/library?q=e&sort=year", headers=EN)).get_data(as_text=True)
    assert 'href="/library?page=2&amp;q=e&amp;sort=year">Next' in page
    pager = page[page.index('<form class="actions pager"'):]
    assert '<input type="hidden" name="q" value="e">' in pager and 'name="sort" value="year">' in pager
    assert 'id="results"' in page and "data-live-search" in page
