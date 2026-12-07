"""The review answer files edited as text on the dashboard (web/editor.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import html
import io
import re
import threading

import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.enrich import genres
from music_librarian.lyrics import awaited
from music_librarian.media import tags
from music_librarian.split import decisions
from music_librarian.web import editor

EN = {"Accept-Language": "en"}


@pytest.fixture
def lib(tmp_path, make_track):
    make_track = partial(make_track, disc=1, disctotal=1)
    root, state = tmp_path / "Music", tmp_path / "state"
    queen = partial(make_track, title="T", artist="Queen", albumartist="Queen")
    for i in range(2):
        tags.write_genre(queen(root / f"Queen/Jazz/0{i} T.m4a", album="Jazz", track=i + 1,
                               composer="Brian May/Roger Taylor"), "Rock")
    tags.write_genre(queen(root / "Queen/Innuendo/01 T.m4a", album="Innuendo", track=1,
                           composer="Freddie Mercury, Brian May"), "Pop")
    state.mkdir()
    (state / "genres.txt").write_text("Rock\nPop\n", encoding="utf-8")
    scan.run(root, state, Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


def built(d, url):
    """The page at `url` once the builds its first request started have ended."""
    page(d, url)
    for thread in threading.enumerate():
        if thread.name == "web-build":
            thread.join()
    return page(d, url)


def read_digest(text):
    return re.search(r'name="read" value="([^"]*)"', text)[1]


def save(d, kind, text, read=None, **form):
    read = read_digest(page(d, f"/reviews/edit/{kind}")) if read is None else read
    return d.client.post(f"/reviews/edit/{kind}", headers=EN,
                         data={"csrf": d.token, "text": text, "read": read, **form})


def test_a_file_not_written_yet_opens_on_its_header(d):
    assert 'href="/reviews/edit/decisions"' in page(d, "/reviews/split/decisions")
    text = html.unescape(page(d, "/reviews/edit/decisions"))
    assert decisions.HEADER in text and 'name="read" value=""' in text


def test_saved_as_typed_then_back_to_the_previous_version(d):
    path = d.state / decisions.FILE
    response = save(d, "decisions", "# mine\r\nBrian May/Roger Taylor => keep\r\n\r\n")
    assert response.status_code == 302 and response.location.startswith("/reviews/split/decisions?saved=")
    assert path.read_text(encoding="utf-8") == "# mine\nBrian May/Roger Taylor => keep\n"
    text = page(d, response.location)
    assert "split-decisions.txt saved." in text and "Back to the previous version" in text
    assert 'name="command" value="split"' in text
    back = {"csrf": d.token, "read": read_digest(text)}
    response = d.client.post("/reviews/edit/decisions/back", data=back)
    assert response.status_code == 302 and "The previous version is back." in page(d, response.location)
    assert path.read_text(encoding="utf-8") == ""
    again = {"csrf": d.token, "read": editor.digest(path)}
    assert d.client.post("/reviews/edit/decisions/back", data=again).status_code == 409


def test_back_refused_once_the_file_changed(d):
    text = page(d, save(d, "aliases", "Queen => Queen\n").location)
    (d.state / "artist-aliases.txt").write_text("Queen => QUEEN\n", encoding="utf-8")
    assert "Back to the previous version" not in page(d, "/reviews/dedupe/aliases?saved=x")
    response = d.client.post("/reviews/edit/aliases/back", data={"csrf": d.token, "read": read_digest(text)})
    assert response.status_code == 409
    assert (d.state / "artist-aliases.txt").read_text(encoding="utf-8") == "Queen => QUEEN\n"


def test_problems_shown_by_line_and_nothing_written(d):
    response = save(d, "aliases", "A => B\nB => A\nnothing here\n")
    text = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 400 and "Not saved." in text
    assert "Line 3: expected “VARIANT => NAME” or “NAME != OTHER”." in text
    assert "Line 1: “A → B → A” leads back to itself." in text
    assert "nothing here" in text and not (d.state / "artist-aliases.txt").exists()


def test_refused_when_the_file_changed_since_it_was_read(d):
    read = read_digest(page(d, "/reviews/edit/awaited"))
    awaited.mark(d.state, [dict(artist="Queen", title="T", album="Jazz", duration=60)])
    response = save(d, "awaited", "Air — Talisman — Moon Safari — 4:16\n", read=read)
    text = response.get_data(as_text=True)
    assert response.status_code == 409 and "Air — Talisman" in text
    assert "Queen — T — Jazz — 1:00" in (d.state / awaited.FILE).read_text(encoding="utf-8")


def test_an_answer_taken_out_asks_its_question_again(d):
    left = re.compile(r'<span class="tile-value">(\d+)</span> <span>credits to settle</span>')
    assert left.search(built(d, "/reviews"))[1] == "2"
    answer = {"csrf": d.token, "credit": "Brian May/Roger Taylor", "choice": "keep"}
    d.client.post("/reviews/split", data=answer)
    assert left.search(built(d, "/reviews"))[1] == "1"
    save(d, "decisions", decisions.HEADER)
    assert left.search(built(d, "/reviews"))[1] == "2"


def test_a_genre_dropped_kept_as_a_name_of_its_new_spelling(d):
    built(d, "/reviews/genres/list")
    path = d.state / "genres.txt"
    response = save(d, "genres", "Rock Dur\nPop\n")
    text = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 200 and "To confirm before saving." in text
    assert "Rock · Tracks: 2" in text
    assert '<option value="Rock Dur" selected>' in text and path.read_text(encoding="utf-8") == "Rock\nPop\n"
    resumed = save(d, "genres", "Rock Dur\nPop\n", confirm="1", resume="1").get_data(as_text=True)
    assert "To confirm" not in resumed and "readonly" not in resumed
    unpicked = {"keep-0-how": "keep", "keep-0": ""}
    assert save(d, "genres", "Rock Dur\nPop\n", confirm="1", **unpicked).status_code == 200
    response = save(d, "genres", "Rock Dur\nPop\n", confirm="1", **{**unpicked, "keep-0": "Rock Dur"})
    assert response.status_code == 302 and path.read_text(encoding="utf-8") == "Rock Dur: Rock\nPop\n"
    assert genres.load(path)[genres.key("Rock")] == "Rock Dur"


def test_a_genre_dropped_let_go_comes_back_to_the_review(d):
    response = save(d, "genres", "Pop\n", confirm="1", **{"keep-0-how": "go", "keep-0": ""})
    assert response.status_code == 302 and (d.state / "genres.txt").read_text(encoding="utf-8") == "Pop\n"
    assert "Rock" in built(d, "/reviews/genres")


def test_a_genre_without_tracks_dropped_at_once(d):
    built(d, "/reviews/genres/list")
    (d.state / "genres.txt").write_text("Rock\nPop\nJazz\n", encoding="utf-8")
    assert save(d, "genres", "Rock\nPop\n").status_code == 302


def test_no_editor_without_a_genre_list(d):
    (d.state / "genres.txt").unlink()
    assert 'href="/reviews/edit/genres"' not in page(d, "/reviews/genres/list")
    assert d.client.get("/reviews/edit/genres").status_code == 404
    assert d.client.get("/reviews/edit/nothing").status_code == 404


def upload(d, kind, data, name="sent.txt", read=None):
    read = read_digest(page(d, f"/reviews/edit/{kind}")) if read is None else read
    return d.client.post(f"/reviews/edit/{kind}/upload", headers=EN, content_type="multipart/form-data",
                         data={"csrf": d.token, "read": read, "file": (io.BytesIO(data), name)})


def test_downloaded_as_the_editor_shows_it(d):
    (d.state / decisions.FILE).write_text("Brian May/Roger Taylor => keep\n", encoding="utf-8")
    response = d.client.get("/reviews/edit/decisions/download")
    assert response.data == b"Brian May/Roger Taylor => keep\n"
    assert response.mimetype == "text/plain"
    assert response.headers["Content-Disposition"] == "attachment; filename=split-decisions.txt"
    assert d.client.get("/reviews/edit/nothing/download").status_code == 404


def test_a_file_sent_shown_with_its_changes_then_saved(d):
    path = d.state / "artist-aliases.txt"
    path.write_text("Queen => Queen\nAir != AIR\n", encoding="utf-8")
    read = read_digest(page(d, "/reviews/edit/aliases"))
    response = upload(d, "aliases", "﻿Queen => QUEEN\r\nAir != AIR\r\nAbba => ABBA\r\n".encode(), read=read)
    text = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 200 and "“sent.txt” is in the text below, not saved yet:" in text
    assert "1 line taken out, 2 lines added." in text
    assert "- Queen => Queen" in text and "+ Abba => ABBA" in text and read_digest(text) == read
    assert path.read_text(encoding="utf-8") == "Queen => Queen\nAir != AIR\n"
    assert save(d, "aliases", "Queen => QUEEN\nAir != AIR\nAbba => ABBA\n", read=read).status_code == 302


def test_a_file_sent_with_problems_shows_them(d):
    response = upload(d, "aliases", b"A => B\nnothing here\n")
    text = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 400 and "Line 2: expected" in text and "nothing here" in text
    assert not (d.state / "artist-aliases.txt").exists()


def test_a_file_sent_that_is_not_text_loads_nothing(d):
    response = upload(d, "aliases", "Beyoncé => BEYONCÉ\n".encode("latin-1"), name="old.txt")
    text = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 400 and "“old.txt” is not UTF-8 text: nothing was loaded." in text
    assert "BEYONC" not in text and not (d.state / "artist-aliases.txt").exists()


def test_nothing_sent_goes_back_to_the_editor(d):
    response = d.client.post("/reviews/edit/aliases/upload", content_type="multipart/form-data",
                             data={"csrf": d.token, "read": ""})
    assert response.status_code == 302 and response.location == "/reviews/edit/aliases"
