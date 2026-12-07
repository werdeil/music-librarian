"""enrich.cover_files: each album's folder.jpg put in place from its best image, on real files."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
import subprocess
from pathlib import Path

import pytest

from music_librarian import cli
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.core.log import Log
from music_librarian.enrich import cover_files
from music_librarian.media import artwork, tags
from music_librarian.split.library import CreditOptions


@pytest.fixture(scope="session")
def image(tmp_path_factory):
    """image(width, height, ext) -> the bytes of an image ffmpeg drew, made once per shape."""
    d = tmp_path_factory.mktemp("images")
    made = {}

    def make(width, height=None, ext=".jpg", colour="red"):
        key = (width, height or width, ext, colour)
        if key not in made:
            path = d / f"{width}x{height or width}-{colour}{ext}"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={colour}:s={width}x"
                            f"{height or width}", "-frames:v", "1", str(path)], check=True)
            made[key] = path.read_bytes()
        return made[key]
    return make


@pytest.fixture
def lib(tmp_path, make_track):
    root = tmp_path / "Musique"
    d = root / "Nirvana" / "Nevermind"
    tracks = [make_track(d / f"0{i} Titre{ext}", title="Titre", album="Nevermind")
              for i, ext in enumerate((".m4a", ".mp3", ".flac"), 1)]
    return root, d, tracks


def embed(tracks, data):
    for track in tracks:
        tags.write_cover(str(track), data)


def run(root, state, *, apply=False):
    lines = []
    log = Log()
    code = cover_files.cover_files_pass(CreditOptions(root=root, apply=apply, state_dir=state),
                                        lambda line: (lines.append(line), log(line)))
    return code, "\n".join(lines)


def files(folder):
    return sorted(p.name for p in folder.iterdir() if not tags.is_music_file(p.name))


def size(path):
    return artwork.image_size(Path(path).read_bytes())


def undo(root, state, out):
    journal = next(line.split(": ", 1)[1] for line in out.splitlines() if line.strip().startswith("journal:"))
    assert cli.main(["undo", journal, "--root", str(root), "--state-dir", str(state), "--apply"]) == 0


@pytest.mark.parametrize("names, first", [
    (["scan.jpg", "cover.jpg"], "cover.jpg"),
    (["cover (1).jpg", "cover.jpg", "front.jpg"], "cover.jpg"),
    (["Cover Front.png", "thumb.jpg"], "Cover Front.png"),
    (["AlbumArtSmall.jpg", "AlbumArt_{1A2B}_Large.jpg"], "AlbumArt_{1A2B}_Large.jpg"),
])
def test_names_ranked(tmp_path, image, names, first):
    for name in names:
        (tmp_path / name).write_bytes(image(300, ext=Path(name).suffix))
    album = cover_files.survey(tmp_path, [], _NoCache())
    assert album.candidates[0].path.name == first


def test_other_words_not_ranked():
    assert cover_files.rank("artist") is None and cover_files.rank("covers") is None
    assert cover_files.rank("Scan01") == (cover_files.RANKS.index("scan"), 1)
    assert cover_files.rank("FOLDER") == (0, 0)


def test_larger_file_first_at_equal_rank(tmp_path, image):
    (tmp_path / "cover1.jpg").write_bytes(image(300))
    (tmp_path / "cover2.jpg").write_bytes(image(800))
    assert cover_files.survey(tmp_path, [], _NoCache()).candidates[0].path.name == "cover2.jpg"


class _NoCache:
    @staticmethod
    def snapshot(_path):
        return None


def test_keep_whatever_the_case(lib, image, tmp_path):
    root, d, tracks = lib
    (d / "Folder.JPG").write_bytes(image(600))
    embed(tracks, image(605))                         # under the 10 px margin
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "keep: 1" in out and "COVER    " not in out
    assert files(d) == ["Folder.JPG"]


def test_upgrade_from_the_tags_then_undone(lib, image, tmp_path):
    root, d, tracks = lib
    old, big = image(300), image(600, colour="blue")
    (d / "folder.jpg").write_bytes(old)
    embed(tracks[:1], big)
    embed(tracks[1:], image(400))
    state = tmp_path / "state"
    code, out = run(root, state)
    assert code == 0 and "COVER    (upgrade)  folder.jpg 300x300 → 600x600 from the tags" in out
    assert (d / "folder.jpg").read_bytes() == old
    code, out = run(root, state, apply=True)
    assert code == 0 and "upgrade: 1" in out
    assert (d / "folder.jpg").read_bytes() == big and files(d) == ["folder.jpg"]
    assert [p.read_bytes() for p in (state / "covers").glob("*-previous.jpg")] == [old]
    undo(root, state, out)
    assert (d / "folder.jpg").read_bytes() == old and files(d) == ["folder.jpg"]


def test_rename_a_cover_before_a_larger_booklet_scan(lib, image, tmp_path):
    root, d, tracks = lib
    cover = image(500)
    (d / "cover.jpg").write_bytes(cover)
    (d / "scan.jpg").write_bytes(image(1500, colour="green"))
    embed(tracks, image(505))
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "COVER    (rename)  cover.jpg → folder.jpg  500x500  Nirvana/Nevermind" in out
    assert (d / "folder.jpg").read_bytes() == cover and files(d) == ["folder.jpg", "scan.jpg"]


def test_bytes_not_name_tell_the_format(lib, image, tmp_path):
    root, d, _tracks = lib
    (d / "front.png").write_bytes(image(400))         # a JPEG
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "rename: 1" in out
    assert size(d / "folder.jpg") == ("jpeg", 400, 400)


def test_from_tags_keeps_the_other_image(lib, image, tmp_path):
    root, d, tracks = lib
    front, big = image(300), image(600, colour="blue")
    (d / "front.jpg").write_bytes(front)
    embed(tracks, big)
    state = tmp_path / "state"
    code, out = run(root, state, apply=True)
    assert code == 0 and \
        "COVER    (from-tags)  folder.jpg from the tags  600x600, front.jpg 300x300 kept" in out
    assert (d / "folder.jpg").read_bytes() == big and (d / "front.jpg").read_bytes() == front
    assert files(d) == ["folder.jpg", "front.jpg"]
    undo(root, state, out)
    assert files(d) == ["front.jpg"]


def test_png_from_tags_when_as_large(lib, image, tmp_path):
    root, d, tracks = lib
    tagged = image(500, colour="blue")
    (d / "cover.png").write_bytes(image(500, ext=".png"))
    embed(tracks, tagged)
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "png-from-tags: 1" in out
    assert (d / "folder.jpg").read_bytes() == tagged and files(d) == ["cover.png", "folder.jpg"]


def test_png_converted_when_larger(lib, image, tmp_path):
    root, d, tracks = lib
    (d / "cover.png").write_bytes(image(600, ext=".png"))
    embed(tracks, image(300))
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "COVER    (png-convert)  cover.png converted → folder.jpg  600x600" in out
    assert size(d / "folder.jpg") == ("jpeg", 600, 600) and files(d) == ["cover.png", "folder.jpg"]


def test_a_png_named_folder_jpg_set_aside(lib, image, tmp_path):
    root, d, _tracks = lib
    png = image(400, ext=".png")
    (d / "folder.jpg").write_bytes(png)
    state = tmp_path / "state"
    code, out = run(root, state, apply=True)
    assert code == 0 and "COVER    (png-convert)  folder.jpg is a PNG, converted to JPEG  400x400" in out
    assert size(d / "folder.jpg") == ("jpeg", 400, 400)
    assert [p.read_bytes() for p in (state / "covers").glob("*-previous.jpg")] == [png]
    undo(root, state, out)
    assert (d / "folder.jpg").read_bytes() == png


def test_empty_from_tags_and_impossible(lib, image, tmp_path, make_track):
    root, d, tracks = lib
    tagged = image(500)
    embed(tracks, tagged)
    bare = make_track(root / "Nirvana" / "Bleach" / "01 Blew.mp3", title="Blew").parent
    code, out = run(root, tmp_path / "state")
    assert code == 0 and "empty-from-tags: 1" in out and "impossible: 1" in out
    assert "MISSING  (no cover in the folder nor in the tags)  Nirvana/Bleach" in out
    assert files(d) == [] and files(bare) == []
    assert run(root, tmp_path / "state", apply=True)[0] == 0
    assert (d / "folder.jpg").read_bytes() == tagged


def test_unranked_image_left_for_the_tags(lib, image, tmp_path):
    root, d, tracks = lib
    (d / "back.jpg").write_bytes(image(900))
    embed(tracks, image(300, colour="blue"))
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "from-tags: 1" in out and files(d) == ["back.jpg", "folder.jpg"]


def test_a_png_in_the_tags_is_no_cover(lib, image, tmp_path):
    root, d, tracks = lib
    embed(tracks, image(500, ext=".png"))
    code, out = run(root, tmp_path / "state", apply=True)
    assert code == 0 and "impossible: 1" in out and files(d) == []


def test_read_back_refused_leaves_the_folder(lib, image, tmp_path, monkeypatch):
    root, d, tracks = lib
    (d / "front.jpg").write_bytes(image(300))
    embed(tracks, image(600))
    monkeypatch.setattr(tags, "read_cover", lambda _path: image(200))   # not what the cache holds
    state = tmp_path / "state"
    code, out = run(root, state, apply=True)
    assert code == 2 and "ERROR    (" in out and "failed: 1" in out
    assert files(d) == ["front.jpg"] and not list((state / "covers").iterdir())


def test_stop_leaves_the_albums(lib, image, tmp_path):
    root, d, tracks = lib
    embed(tracks, image(500))
    STOP.set()
    code, _out = run(root, tmp_path / "state", apply=True)
    assert code == EXIT_STOPPED and files(d) == []
