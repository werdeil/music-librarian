"""An album's tracks deleted from the dashboard, once confirmed twice."""
import html
import json
import os
import re

import pytest

from music_librarian.core.log import Log
from music_librarian.integrations import lyrion
from music_librarian.web import library

EN = {"Accept-Language": "en"}
URL = "/library/album/delete"
ONE = "Beyonce/4/01 Run the World.m4a"


def seen_of(page):
    return html.unescape(re.search(r'name="seen" value="([^"]*)"', page)[1])


def picking(d, folder="Beyonce/4"):
    return d.client.get(URL, query_string={"folder": folder}, headers=EN).get_data(as_text=True)


def post(d, seen, **form):
    return d.client.post(URL, headers=EN, data={"csrf": d.token, "folder": "Beyonce/4", "seen": seen, **form})


def searching(d, words=""):
    return d.client.get("/library/delete", query_string={"q": words}, headers=EN).get_data(as_text=True)


def test_album_searched_for_from_the_passes(dashboard, settled):
    home = settled(lambda: dashboard.client.get("/", headers=EN)).get_data(as_text=True)
    assert 'action="/library/delete"' in home
    page = dashboard.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert "/library/delete" not in page and URL not in page
    assert URL not in searching(dashboard) and "No album matches" in searching(dashboard, "nobody")
    page = searching(dashboard, "beyonce")
    assert f'href="{URL}?folder=Beyonce/4&amp;q=beyonce"' in page and "Hits" not in page


def test_album_list_still_built(dashboard, monkeypatch):
    monkeypatch.setattr(library.Index, "catalog", lambda self: None)
    page = searching(dashboard, "beyonce")
    assert "No album matches" not in page and "<progress" in page


def test_way_back_to_the_search_kept(dashboard):
    back = 'href="/library/delete?q=beyonce"'
    page = dashboard.client.get(URL, query_string={"folder": "Beyonce/4", "q": "beyonce"},
                                headers=EN).get_data(as_text=True)
    assert back in page and [name for name, *_ in json.loads(seen_of(page))] == \
        ["01 Run the World.m4a", "02 Best Thing.m4a"]
    page = post(dashboard, seen_of(page), track="0", q="beyonce").get_data(as_text=True)
    assert back in page and 'name="q" value="beyonce"' in page


def test_nothing_queued_until_confirmed_twice(dashboard, lib):
    page = post(dashboard, seen_of(picking(dashboard)), track="0").get_data(as_text=True)
    assert "Delete this track?" in page and ONE in page and "Best Thing" not in page
    assert 'data-unlocks="delete-button"' in page and 'id="delete-button"' in page
    assert "removed too" not in page and dashboard.requests.pending() == []
    seen = seen_of(page)
    page = post(dashboard, seen, track="0", apply="1").get_data(as_text=True)
    assert "Tick the box to confirm." in page and dashboard.requests.pending() == []
    post(dashboard, seen, track="0", confirm="1")
    assert dashboard.requests.pending() == [] and (lib / ONE).exists()


def test_track_deleted_then_undone_from_the_album_page(dashboard, lib, settled):
    seen = seen_of(post(dashboard, seen_of(picking(dashboard)), track="0").get_data(as_text=True))
    followed = post(dashboard, seen, track="0", confirm="1", apply="1").location
    assert followed.startswith("/library/album?folder=Beyonce/4&request=")
    dashboard.requests.tick(Log())
    assert not (lib / ONE).exists() and (lib / "Beyonce/4/folder.jpg").exists()
    page = settled(lambda: dashboard.client.get(followed, headers=EN)).get_data(as_text=True)
    journal = re.search(r'name="journal" value="([^"]+)"', page)[1]
    dashboard.client.post("/passes", data={"csrf": dashboard.token, "command": "undo", "journal": journal,
                                           "apply": "1", "album": "Beyonce/4"})
    dashboard.requests.tick(Log())
    assert (lib / ONE).exists()


def test_whole_album_deleted_with_its_folder(dashboard, lib, settled):
    page = post(dashboard, seen_of(picking(dashboard)), track=["0", "1"]).get_data(as_text=True)
    assert "Delete these 2 tracks?" in page and "Beyonce/4/folder.jpg" in page and "removed too" in page
    followed = post(dashboard, seen_of(page), track=["0", "1"], confirm="1", apply="1").location
    assert followed.startswith("/requests/")
    dashboard.requests.tick(Log())
    assert not (lib / "Beyonce").exists()
    page = dashboard.client.get(followed, headers=EN, follow_redirects=True).get_data(as_text=True)
    assert "Deletion" in page and 'name="journal"' in page
    page = settled(lambda: dashboard.client.get("/library", headers=EN)).get_data(as_text=True)
    assert "Beyonce/4" not in page
    assert dashboard.client.get(URL, query_string={"folder": "Beyonce/4"}).status_code == 404


def test_none_ticked(dashboard):
    page = post(dashboard, seen_of(picking(dashboard))).get_data(as_text=True)
    assert "No track is ticked." in page


def test_track_changed_since_shown_refused(dashboard, lib):
    seen = seen_of(picking(dashboard))
    os.utime(lib / ONE, (1, 1))
    answer = post(dashboard, seen, track="0", confirm="1", apply="1")
    assert answer.status_code == 409 and "A track changed since" in answer.get_data(as_text=True)
    assert dashboard.requests.pending() == []


@pytest.mark.parametrize("seen", ["", "[1]", '[["../../x.m4a", 1, 1]]', '[["folder.jpg", 1, 1]]'])
def test_forged_form_refused(dashboard, seen):
    assert post(dashboard, seen, track="0").status_code == 400


def test_not_among_the_passes_run_from_the_home_page(dashboard):
    answer = dashboard.client.post("/passes", data={"csrf": dashboard.token, "command": "delete"})
    assert answer.status_code == 403


def test_watch_asks_lyrion_for_a_scan_after_a_deletion(lib, tmp_path, serve, lyrion_db, server):
    db = lyrion.Lyrion(lyrion_db, "/music", lib, tmp_path / "backups", lyrion.Scan(server.url), rescans=True)
    d = serve(lib, tmp_path / "state", tmp_path / "Inbox", db)
    post(d, seen_of(picking(d)), track="0", confirm="1", apply="1")
    d.requests.tick(Log())
    lyrion.rescan(db, Log(), keep=True)   # as watch's loop does after its jobs
    assert not (lib / ONE).exists() and server.started == 1
