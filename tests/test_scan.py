"""scan: the library's metadata read into the cache, then only what changed."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
import pytest

from music_librarian import cli, scan
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.media import tags


@pytest.fixture
def lib(tmp_path, make_track):
    root = tmp_path / "Musique"
    tracks = [make_track(root / "A" / "B" / f"0{i}.m4a", title=f"T{i}") for i in (1, 2)]
    tags.write_genre(str(tracks[0]), "Rock")
    make_track(root / "C" / "D" / "01.mp3", title="T3")
    return root, tracks


def run(root, tmp_path):
    return cli.main(["scan", "--root", str(root), "--state-dir", str(tmp_path / "state")])


def test_second_scan_from_cache(lib, tmp_path, capsys):
    root, tracks = lib
    assert run(root, tmp_path) == 0
    out = capsys.readouterr().out
    assert "files: 3" in out and "read: 3" in out and "from cache:" not in out
    assert "       1  Rock" in out and "       2  (none)" in out
    tags.write_genre(str(tracks[1]), "Rock")
    assert run(root, tmp_path) == 0
    out = capsys.readouterr().out
    assert "read: 1" in out and "from cache: 2" in out and "       2  Rock" in out


def test_force_reads_everything(lib, tmp_path, capsys):
    root, _ = lib
    run(root, tmp_path)
    assert cli.main(["scan", "--root", str(root), "--state-dir", str(tmp_path / "state"), "--force"]) == 0
    out = capsys.readouterr().out
    forced = out.split("[SCAN --force]")[1]
    assert "read: 3" in forced and "from cache:" not in forced


def test_deleted_files_removed(lib, tmp_path, capsys):
    root, tracks = lib
    run(root, tmp_path)
    tracks[1].unlink()
    assert run(root, tmp_path) == 0
    out = capsys.readouterr().out
    assert "files: 2" in out and "removed: 1" in out


def test_stop_keeps_the_cache(lib, tmp_path, capsys):
    root, _ = lib
    run(root, tmp_path)
    STOP.set()
    assert run(root, tmp_path) == EXIT_STOPPED
    assert "removed:" not in capsys.readouterr().out


def test_progress_shows_the_total(lib, tmp_path, monkeypatch, capsys):
    root, _ = lib
    monkeypatch.setattr(scan, "PROGRESS_EVERY", 2)
    assert run(root, tmp_path) == 0
    out = capsys.readouterr().out
    assert "SCAN     3 files to go through" in out
    assert "SCAN     2/3 files, 2 read, under a minute spent, under a minute left" in out


def test_progress_line():
    line = scan.progress(6000, 6000, 24000, scan.time.time() - 300)
    assert line == "SCAN     6000/24000 files, 6000 read, ~5 min spent, ~15 min left"
    assert scan.progress(10, 24000, 24000, scan.time.time()).endswith("under a minute spent")


def test_genre_list_written_once(lib, tmp_path, capsys):
    root, tracks = lib
    path = tmp_path / "state" / "genres.txt"
    assert run(root, tmp_path) == 0
    assert f"GENRES   1 genre of the library written to {path}" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8").splitlines()[-1] == "Rock"
    tags.write_genre(str(tracks[1]), "Jazz")
    assert run(root, tmp_path) == 0
    assert "GENRES" not in capsys.readouterr().out and "Jazz" not in path.read_text(encoding="utf-8")


def test_no_genre_list_from_a_stopped_scan(lib, tmp_path):
    STOP.set()
    run(lib[0], tmp_path)
    assert not (tmp_path / "state" / "genres.txt").exists()


def test_summary_counts_the_covers_by_smaller_side(tmp_path, make_track, image, capsys):
    root = tmp_path / "Musique"
    for n, (width, height) in enumerate(((250, 250), (640, 480), (640, 640), (3000, 3000)), 1):
        make_track(root / "A" / "B" / f"0{n}.flac", cover=image(f"{n}.jpg", width, height))
    make_track(root / "A" / "B" / "05.flac", cover=b"\xff\xd8 not an image")
    make_track(root / "A" / "B" / "06.flac")
    assert run(root, tmp_path) == 0
    covers = capsys.readouterr().out.split("--- Embedded covers by smaller side ---")[1]
    assert covers.split("\n")[1:] == ["            < 300 px: 1", "          300-499 px: 1",
                                      "          500-799 px: 1", "          >= 1500 px: 1",
                                      "        size unknown: 1", "       without cover: 1", ""]


def test_tag_names_listed_by_format_when_asked(lib, tmp_path, capsys):
    root, _ = lib
    run(root, tmp_path)
    assert "Tag names" not in capsys.readouterr().out
    assert cli.main(["scan", "--root", str(root), "--state-dir", str(tmp_path / "state"), "--tags"]) == 0
    out = capsys.readouterr().out
    assert "[SCAN --tags]" in out and "from cache: 3" in out
    listed = out.split("--- Tag names of 2 m4a tracks ---")[1]
    assert "--- Tag names of 1 mp3 track ---" in listed
    assert "       2  \xa9nam\n" in listed and "       1  \xa9gen\n" in listed
    assert "       1  TIT2\n" in listed and "Rock" not in listed and "T1" not in listed
