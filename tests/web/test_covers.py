"""The review of the albums whose cover is small, a sharper one looked up online by hand only."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import io
import json
import re
import subprocess

import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.editions import covers as online
from music_librarian.media import artwork, tags
from music_librarian.web import covers

EN = {"Accept-Language": "en"}


def jpeg(tmp_path, side):
    out = tmp_path / f"{side}.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=blue:s={side}x{side}",
                    "-frames:v", "1", str(out)], check=True)
    return out.read_bytes()


@pytest.fixture
def d(tmp_path, make_track, serve):
    root = tmp_path / "Music"
    for artist, album, side in (("A", "Small", 200), ("B", "Mid", 400), ("C", "Big", 800)):
        cover = jpeg(tmp_path, side)
        for n in (1, 2):
            make_track(root / f"{artist}/{album}/0{n} T{n}.flac", title=f"T{n}", artist=artist,
                       albumartist=artist, album=album, track=n, disc=1, disctotal=1, cover=cover)
        (root / artist / album / "folder.jpg").write_bytes(cover)
    scan.run(root, tmp_path / "state", Log())
    return serve(root, tmp_path / "state", tmp_path / "Inbox")


@pytest.fixture
def looked_up(monkeypatch, tmp_path):
    """The albums looked up, each found the 1200 px cover of its artist and title, then none once
    that one is skipped; with what was skipped, when anything was."""
    asked, image = [], jpeg(tmp_path, 1200)

    def look_up(album, side, skip=frozenset(), _told=None):
        asked.append((album["artist"], album["title"], side, *([sorted(skip)] if skip else [])))
        if skip:
            return online.Found()
        return online.Found(online.Candidate("deezer", album["artist"], album["title"], True,
                                             "https://cdn/x.jpg", image, 1200, 1200, "https://cdn/xl"))
    monkeypatch.setattr(online, "look_up", look_up)
    return asked


@pytest.fixture
def offline(monkeypatch):
    def refused(*_args):
        raise AssertionError("looked up without being asked")
    monkeypatch.setattr(online, "look_up", refused)


def card(page):
    found = re.search(r'<span class="tile-value">(\d+)</span> <span>albums under (\d+)', page)
    return (int(found[1]), int(found[2])) if found else None


@pytest.mark.usefixtures("offline")
def test_card_counts_the_albums_under_the_threshold(d, settled, monkeypatch):
    page = settled(lambda: d.client.get("/reviews", headers=EN)).get_data(as_text=True)
    assert card(page) == (2, 500) and 'href="/reviews/covers/questions">See the list</a>' in page
    monkeypatch.setattr(artwork, "SMALL", 300)
    assert card(d.client.get("/reviews", headers=EN).get_data(as_text=True)) == (1, 300)


def test_one_threshold_for_every_small_cover():
    assert artwork.small_below({}) == 500
    assert artwork.small_below({"SMALL_COVER_BELOW": "300"}) == 300
    assert artwork.small_below({"SMALL_COVER_BELOW": "nonsense"}) == 500


@pytest.mark.usefixtures("offline")
def test_the_smallest_first_nothing_looked_up(d, settled, monkeypatch):
    page = settled(lambda: d.client.get("/reviews/covers", headers=EN)).get_data(as_text=True)
    assert "Question 1 of 2" in page and "A – Small" in page and "200 × 200" in page
    assert 'action="/reviews/covers/look-up"' in page and 'action="/reviews/covers/take"' not in page
    assert "(MusicBrainz, iTunes, Deezer)" in page
    monkeypatch.setenv("DISCOGS_TOKEN", "t0k")
    page = d.client.get("/reviews/covers?from=1", headers=EN).get_data(as_text=True)
    assert "(MusicBrainz, iTunes, Deezer, Discogs)" in page
    assert "Question 2 of 2" in page and "B – Mid" in page


def test_a_candidate_shown_beside_the_cover(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small"}).get_data(as_text=True)
    assert looked_up == [("A", "Small", 200)]
    assert "1200 × 1200" in page and ">exact</span>" in page and "Deezer" in page
    name = re.search(r'name="image" value="([0-9a-f]{32}\.jpg)"', page)[1]
    assert artwork.image_size(d.client.get(f"/library/upload/{name}").data)[1:] == (1200, 1200)
    assert not (d.ctx.state_dir / covers.FILE).exists()
    gone = d.client.post("/reviews/covers/look-up", data={"csrf": d.token, "folder": "Z/None"})
    assert gone.status_code == 404


def test_looked_up_under_the_names_typed(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    data = {"csrf": d.token, "folder": "A/Small", "artist": "Alias", "title": " "}
    page = d.client.post("/reviews/covers/look-up", headers=EN, data=data).get_data(as_text=True)
    assert looked_up == [("Alias", "Small", 200)]
    asked = re.search(r'<form[^>]*id="cover-look-up"[^>]*>.*?</form>', page, re.S)[0]
    assert 'name="artist" value="Alias"' in asked and 'name="title" value="Small"' in asked
    assert page.count('form="cover-look-up"') == 1 and 'cover-names" open' not in page
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data=data | {"skip": "https://cdn/xl"}).get_data(as_text=True)
    assert 'name="artist" value="Alias"' in page and 'cover-names" open' in page


def test_the_progress_of_a_lookup(d, settled, monkeypatch):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    progress = lambda: d.client.application.test_client().get("/reviews/covers/look-up?folder=A/Small").json
    seen = []

    def look_up(_album, _side, _skip, told):
        told(False, 3, ("itunes", "deezer"))
        seen.append(progress())
        raise RuntimeError
    monkeypatch.setattr(online, "look_up", look_up)
    assert progress() == {}
    with pytest.raises(RuntimeError):
        d.client.application.testing = True
        d.client.post("/reviews/covers/look-up", data={"csrf": d.token, "folder": "A/Small"})
    assert seen == [{"title_only": False, "total": 3, "done": 1, "waiting": "iTunes, Deezer"}]
    assert progress() == {}


def test_a_blank_artist_stays_blank(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small", "artist": " ", "title": "Small"})
    assert looked_up == [("", "Small", 200)]
    assert page.get_data(as_text=True).count('name="artist" value=""') == 1


def test_a_compilation_is_searched_as_various_artists(tmp_path, make_track, serve, settled):
    root, cover = tmp_path / "Music", jpeg(tmp_path, 200)
    make_track(root / "Compilations/Hits/01 One.flac", title="One", artist="U2", album="Hits", track=1,
               compilation=True, cover=cover)
    scan.run(root, tmp_path / "state", Log())
    d = serve(root, tmp_path / "state", tmp_path / "Inbox")
    page = settled(lambda: d.client.get("/reviews/covers", headers=EN)).get_data(as_text=True)
    assert 'name="artist" value="Various Artists"' in page and 'name="title" value="Hits"' in page


def test_another_name_than_the_tags_drops_the_ids(tmp_path, make_track):
    make_track(tmp_path / "A/01 T.flac", title="T", artist="A", album="Small", track=1,
               extra={"musicbrainz_albumid": "some-id", "discogs_release_id": "7"})

    def asked(**typed):
        album = covers.album_asked(tmp_path / "A", typed)
        return album["mbid"], album["discogs"]
    assert asked() == asked(artist="A", title="Small") == asked(title="") == ("some-id", "7")
    assert asked(title="Other") == asked(artist="Alias") == ("", "")


def test_another_one_skips_the_candidates_shown(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small"}).get_data(as_text=True)
    asked = re.search(r'<form[^>]*id="cover-look-up"[^>]*>.*?</form>', page, re.S)[0]
    assert 'name="skip" value="https://cdn/xl"' in asked
    assert '<button type="submit" form="cover-look-up">Another one</button>' in page
    skipped = ["https://cdn/a", "https://cdn/xl"]
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small", "skip": skipped})
    assert looked_up[-1] == ("A", "Small", 200, ["https://cdn/a", "https://cdn/xl"])
    assert "No other cover found." in page.get_data(as_text=True)


def test_opened_from_the_album_page(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    album = d.client.get("/library/album?folder=C/Big", headers=EN).get_data(as_text=True)
    assert '<a class="cover-pick" href="/reviews/covers?folder=C/Big"' in album
    page = d.client.get("/reviews/covers?folder=C/Big", headers=EN).get_data(as_text=True)
    assert "C – Big" in page and "This album" in page and "Back to the album" in page
    assert not re.search(r"Question \d", page) and "/reviews/covers/later" not in page
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "C/Big", "opened": "1"}).get_data(as_text=True)
    assert looked_up == [("C", "Big", 800)] and page.count('name="opened" value="1"') == 4
    name = re.search(r'name="image" value="([0-9a-f]{32}\.jpg)"', page)[1]
    taken = d.client.post("/reviews/covers/take",
                          data={"csrf": d.token, "folder": "C/Big", "image": name, "opened": "1"})
    assert taken.location.startswith("/library/album?folder=C/Big&request=")
    kept = d.client.post("/reviews/covers/keep", data={"csrf": d.token, "folder": "C/Big", "opened": "1"})
    assert kept.location == "/library/album?folder=C/Big"
    assert d.client.get("/reviews/covers?folder=Z/None").status_code == 404


def test_a_candidate_has_to_beat_the_largest_cover_at_hand(d, settled, looked_up, tmp_path):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    folder = d.ctx.root / "A/Small"
    assert covers.best_side(d.ctx.state_dir, folder) == 200
    (folder / "folder.jpg").write_bytes(jpeg(tmp_path, 900))
    assert covers.best_side(d.ctx.state_dir, folder) == 900
    d.client.post("/reviews/covers/look-up", data={"csrf": d.token, "folder": "A/Small"})
    assert looked_up == [("A", "Small", 900)]


def test_taking_it_replaces_folder_jpg_alone(d, settled, looked_up):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small"}).get_data(as_text=True)
    name = re.search(r'name="image" value="([0-9a-f]{32}\.jpg)"', page)[1]
    answer = d.client.post("/reviews/covers/take", headers=EN,
                           data={"csrf": d.token, "folder": "A/Small", "image": name})
    assert answer.status_code == 302 and "/reviews/covers?done=" in answer.location
    (asked,) = d.requests.pending()
    assert (asked.command, asked.apply) == ("cover", True)
    assert asked.options == {"folder": "A/Small", "image": name, "no_embed": True}
    assert json.loads((d.ctx.state_dir / covers.FILE).read_text()) == {"A/Small": {"sizes": [200, 1200],
                                                                                   "kept": False}}
    page = d.client.get(answer.location, headers=EN).get_data(as_text=True)
    assert "cover replaced" in page and "B – Mid" in page and "Question 1 of 1" in page
    assert 'action="/reviews/covers/taken/undo"' in page and 'name="request" value="1"' in page
    assert card(d.client.get("/reviews", headers=EN).get_data(as_text=True)) == (1, 500)
    d.requests.tick(Log())
    assert asked.code == 0
    assert artwork.image_size((d.ctx.root / "A/Small/folder.jpg").read_bytes())[1:] == (1200, 1200)
    assert artwork.image_size(tags.read_cover(d.ctx.root / "A/Small/01 T1.flac"))[1:] == (200, 200)
    assert len(looked_up) == 1
    undone = d.client.post("/reviews/covers/taken/undo",
                           data={"csrf": d.token, "folder": "A/Small", "request": "1", "from": "0"})
    assert undone.location.endswith("/reviews/covers?from=0")
    assert json.loads((d.ctx.state_dir / covers.FILE).read_text()) == {}
    (back,) = d.requests.pending()
    assert (back.command, back.apply) == ("undo", True)
    d.requests.tick(Log())
    assert artwork.image_size((d.ctx.root / "A/Small/folder.jpg").read_bytes())[1:] == (200, 200)


def send(d, data, name="cover.jpg", folder="A/Small", **form):
    return d.client.post("/reviews/covers/upload", headers=EN, content_type="multipart/form-data",
                         data={"csrf": d.token, "folder": folder, "image": (io.BytesIO(data), name), **form})


@pytest.mark.usefixtures("offline")
def test_a_file_sent_shown_then_taken_as_it_is(d, settled, tmp_path, image):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = send(d, image("cover.webp", 2400, 1200), "cover.webp", opened="1").get_data(as_text=True)
    assert "Your file" in page and "2400 × 1200" in page and "Another one" not in page
    name = re.search(r'name="image" value="([0-9a-f]{32}\.jpg)"', page)[1]
    assert artwork.image_size(d.client.get(f"/library/upload/{name}").data) == ("jpeg", 2400, 1200)
    taken = d.client.post("/reviews/covers/take",
                          data={"csrf": d.token, "folder": "A/Small", "image": name, "opened": "1"})
    assert taken.location.startswith("/library/album?folder=A/Small&request=")
    (asked,) = d.requests.pending()
    assert asked.options == {"folder": "A/Small", "image": name, "no_embed": True}
    small = send(d, jpeg(tmp_path, 100), folder="C/Big").get_data(as_text=True)
    assert "100 × 100" in small and 'action="/reviews/covers/take"' in small


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("data", [b"not an image at all", b""])
def test_a_file_that_is_no_image_refused(d, settled, data):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    refused = send(d, data)
    assert refused.status_code == 400
    assert "This file is not a readable image." in refused.get_data(as_text=True)
    assert not (d.ctx.state_dir / "uploads").exists()


@pytest.mark.usefixtures("offline")
def test_a_file_too_large(d, settled):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    d.client.application.config["MAX_CONTENT_LENGTH"] = 1000
    response = send(d, b"\xff" * 2000)
    assert response.status_code == 413 and "Image too large" in response.get_data(as_text=True)


@pytest.mark.usefixtures("offline")
def test_kept_then_undone(d, settled):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    answer = d.client.post("/reviews/covers/keep", data={"csrf": d.token, "folder": "A/Small"})
    kept = {"A/Small": {"sizes": [200], "kept": True}}
    assert json.loads((d.ctx.state_dir / covers.FILE).read_text()) == kept
    page = d.client.get(answer.location, headers=EN).get_data(as_text=True)
    assert "→</span><span class=\"part\">kept</span>" in page and "Undo this answer" in page
    assert "B – Mid" in page
    d.client.post("/reviews/covers/undo", data={"csrf": d.token, "folder": "A/Small"})
    assert json.loads((d.ctx.state_dir / covers.FILE).read_text()) == {}
    assert "A – Small" in d.client.get("/reviews/covers", headers=EN).get_data(as_text=True)


@pytest.mark.usefixtures("offline")
def test_the_kept_covers_listed_and_put_back(d, settled):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    d.client.post("/reviews/covers/keep", data={"csrf": d.token, "folder": "B/Mid"})
    covers.Answers(d.ctx.state_dir).put("A/Small", [200, 1200])
    reviews = d.client.get("/reviews", headers=EN).get_data(as_text=True)
    assert '<a class="button" href="/reviews/covers/kept">Answers (1)</a>' in reviews
    review = d.client.get("/reviews/covers", headers=EN).get_data(as_text=True)
    assert 'href="/reviews/covers/kept?review=1">Answers (1)</a>' in review
    page = d.client.get("/reviews/covers/kept?review=1", headers=EN).get_data(as_text=True)
    assert '<a href="/library/album?folder=B/Mid">B – Mid</a>' in page and "400\u00a0px" in page
    assert "A/Small" not in page and 'href="/reviews/covers">' in page
    back = d.client.post("/reviews/covers/undo", data={"csrf": d.token, "folder": "B/Mid", "back": "kept",
                                                       "review": "1"})
    assert back.location == "/reviews/covers/kept?review=1"
    assert "No line yet." in d.client.get(back.location, headers=EN).get_data(as_text=True)
    assert card(d.client.get("/reviews", headers=EN).get_data(as_text=True)) == (1, 500)


def test_answers_of_the_earlier_form_still_read(tmp_path):
    (tmp_path / covers.FILE).write_text('{"A": [200], "B": [200, 1200], "C": "nonsense"}')
    answers = covers.Answers(tmp_path)
    assert answers.get() == {"A": [200], "B": [200, 1200]} and answers.kept() == {"A": [200]}


@pytest.mark.usefixtures("offline")
def test_put_off_with_later(d, settled):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    d.client.post("/reviews/covers/later", data={"csrf": d.token, "later": "A/Small"})
    assert "B – Mid" in d.client.get("/reviews/covers", headers=EN).get_data(as_text=True)


def test_a_cover_pass_whose_image_is_gone(d):
    asked = d.requests.submit("cover", {"folder": "A/Small", "image": "0" * 32 + ".jpg"}, True)
    d.requests.tick(Log())
    assert asked.code == 2


def test_the_list_opens_each_album(d, settled):
    text = settled(lambda: d.client.get("/reviews/covers/questions", headers=EN)).get_data(as_text=True)
    assert re.findall(r'<span class="work-title">([^<]+)</span>', text) == ["Small", "Mid"]
    assert re.findall(r'<li><a href="([^"]+)">', text) == ["/reviews/covers?from=0", "/reviews/covers?from=1"]
    assert "200\u00a0px" in text and 'href="/reviews/covers/kept">Answers (0)</a>' in text
    later = {"csrf": d.token, "later": "A/Small", "from": "0"}
    assert d.client.post("/reviews/covers/later", data=later).location.endswith("/reviews/covers?from=0")
    text = d.client.get("/reviews/covers/questions", headers=EN).get_data(as_text=True)
    assert re.findall(r'<span class="work-title">([^<]+)</span>', text) == ["Mid", "Small"]
    assert '<span class="badge">later</span>' in text


@pytest.mark.usefixtures("looked_up")
def test_a_cover_taken_then_taken_back_before_its_pass(d, settled):
    settled(lambda: d.client.get("/reviews/covers", headers=EN))
    page = d.client.post("/reviews/covers/look-up", headers=EN,
                         data={"csrf": d.token, "folder": "A/Small"}).get_data(as_text=True)
    name = re.search(r'name="image" value="([0-9a-f]{32}\.jpg)"', page)[1]
    d.client.post("/reviews/covers/take", data={"csrf": d.token, "folder": "A/Small", "image": name})
    (asked,) = d.requests.pending()
    taken = {"csrf": d.token, "folder": "A/Small", "request": str(asked.id)}
    d.client.post("/reviews/covers/taken/undo", data=taken)
    assert asked.state == "cancelled" and not d.requests.pending()
    assert "A – Small" in d.client.get("/reviews/covers", headers=EN).get_data(as_text=True)   # asked again
    assert d.client.post("/reviews/covers/taken/undo", data={**taken, "folder": "B/Mid"}).status_code == 404
