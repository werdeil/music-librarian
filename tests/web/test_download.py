"""An album's tracks downloaded from the dashboard."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import io
import re
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest

from music_librarian.web import app as web, download

EN = {"Accept-Language": "en"}
URL = "/library/album/download"
TRACKS = ["01 Run the World.m4a", "02 Best Thing.m4a"]


@pytest.fixture
def d(lib, tmp_path):
    stopped = threading.Event()
    ctx = web.Context(root=lib, inbox=tmp_path / "Inbox", state_dir=tmp_path / "state")
    client = web.create_app(ctx, stopped=stopped).test_client()
    token = re.search(r'name="csrf" value="([^"]+)"',
                      client.get(f"{URL}?folder=Beyonce/4", headers=EN).get_data(as_text=True))[1]

    def ask(tracks, convert=True, folder="Beyonce/4"):
        return client.post(URL, headers=EN, data={"csrf": token, "folder": folder, "track": tracks,
                                                  **({"convert": "1"} if convert else {})})

    def ready(tracks, convert=True, folder="Beyonce/4"):
        page = ask(tracks, convert, folder).location
        deadline = time.monotonic() + 30
        while not client.get(f"{page}/state").json["ready"] and time.monotonic() < deadline:
            time.sleep(0.02)
        return page
    yield SimpleNamespace(client=client, ask=ask, ready=ready, state=tmp_path / "state", stopped=stopped)
    stopped.set()


def test_offered_by_the_menu_of_the_album_read_only_too(d):
    page = d.client.get("/library/album?folder=Beyonce/4", headers=EN).get_data(as_text=True)
    assert f'href="{URL}?folder=Beyonce/4"' in page and "/library/album/delete" not in page


def test_album_as_mp3(d, lib):
    page = d.ready(TRACKS)
    assert f'href="{page}/file"' in d.client.get(page, headers=EN).get_data(as_text=True)
    sent = d.client.get(f"{page}/file")
    assert "4.zip" in sent.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(sent.data)) as held:
        assert held.namelist() == ["4/01 Run the World.mp3", "4/02 Best Thing.mp3", "4/folder.jpg"]
    assert sorted(p.name for p in (lib / "Beyonce/4").iterdir()) == [*TRACKS, "folder.jpg"]


def test_one_original_track_sent_as_it_is(d, lib):
    sent = d.client.get(f"{d.ready(TRACKS[:1], convert=False)}/file")
    assert sent.data == (lib / "Beyonce/4" / TRACKS[0]).read_bytes()


def test_two_tracks_of_one_name_both_kept(d, lib, make_track):
    make_track(lib / "Beyonce/4/01 Run the World.mp3", title="Run")
    sent = d.client.get(f"{d.ready(['01 Run the World.m4a', '01 Run the World.mp3'])}/file")
    with zipfile.ZipFile(io.BytesIO(sent.data)) as held:
        assert held.namelist()[:2] == ["4/01 Run the World.mp3", "4/01 Run the World (2).mp3"]


def test_failure_told_and_nothing_left(d, lib):
    (lib / "Beyonce/4/03 Broken.flac").write_bytes(b"no audio")
    page = d.ready(["03 Broken.flac"])
    assert "Failed: ffmpeg failed on 03 Broken.flac" in d.client.get(page, headers=EN).get_data(as_text=True)
    assert d.client.get(f"{page}/file").status_code == 404 and not list((d.state / "downloads").iterdir())


def test_download_dropped_once_kept_long_enough(d, monkeypatch):
    monkeypatch.setattr(download, "KEEP_SECONDS", 0)
    page = d.ready(TRACKS[:1])
    for thread in threading.enumerate():
        if thread.name == "web-download":
            thread.join()
    assert d.client.get(page).status_code == 404 and not list((d.state / "downloads").iterdir())


def test_nothing_outside_the_album_is_taken(d):
    assert d.ask([]).status_code == 400
    assert d.ask(["../../Compilations/Hits/01 One.flac", "folder.jpg"]).status_code == 400
    assert d.ask(TRACKS, folder="../state").status_code == 404
    assert d.client.get(f"{URL}?folder=nowhere").status_code == 404


def test_choice_to_convert_kept_when_no_track_is_ticked(d):
    box = 'name="convert" value="1"'
    assert f"{box} checked" in d.ask([]).get_data(as_text=True)
    page = d.ask([], convert=False).get_data(as_text=True)
    assert box in page and f"{box} checked" not in page


def test_no_room_refused(d, monkeypatch):
    monkeypatch.setattr(download.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
    assert d.ask(TRACKS).status_code == 507
