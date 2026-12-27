"""delete: tracks taken out of the library, with the folders left empty (delete.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import os
import shutil
import time

import pytest

from music_librarian import cli, delete
from music_librarian.core import runs
from music_librarian.core.lock import EXIT_LOCKED, EXIT_STOPPED, STOP, locked
from music_librarian.core.log import Log
from music_librarian.media.metadata_cache import MetadataCache

ONE, TWO = "Beyonce/4/01 T1.m4a", "Beyonce/4/02 T2.mp3"


@pytest.fixture
def lib(tmp_path, make_track):
    root = tmp_path / "Music"
    for n, ext in ((1, ".m4a"), (2, ".mp3")):
        make_track(root / f"Beyonce/4/0{n} T{n}{ext}", title=f"T{n}", artist="Beyonce", album="4", track=n)
    make_track(root / "Moby/Play/01 Honey.m4a", title="Honey", artist="Moby", album="Play", track=1)
    (root / "Beyonce/4/folder.jpg").write_bytes(b"cover")
    (root / "Beyonce/4/.DS_Store").write_bytes(b"junk")
    return root


@pytest.fixture
def run(lib, tmp_path):
    def run_delete(*args):
        return cli.main(["delete", "--root", str(lib), "--state-dir", str(tmp_path / "state"), *args])
    run_delete.state = tmp_path / "state"
    return run_delete


def held(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def undo(run, lib):
    [journal] = (run.state / "journal").glob("*.jsonl")
    return cli.main(["undo", str(journal), "--root", str(lib), "--state-dir", str(run.state), "--apply"])


def test_dry_run_changes_nothing(lib, run, capsys):
    before = held(lib)
    assert run("Beyonce/4") == 0
    out = capsys.readouterr().out
    assert f"DELETE   {ONE}" in out and "DELETE   (no track left beside it)  Beyonce/4/folder.jpg" in out
    assert "FOLDER   (left empty)  Beyonce\n" in out and "FOLDER   (left empty)  Beyonce/4\n" in out
    assert "to delete: 2" in out and "folders to remove: 2" in out
    assert held(lib) == before and not (run.state / delete.TRASH).exists()


def test_one_track_leaves_the_rest_of_its_album(lib, run):
    assert run(ONE, "--apply", "--yes") == 0
    assert held(lib / "Beyonce") == ["4/.DS_Store", "4/02 T2.mp3", "4/folder.jpg"]


def test_album_deleted_with_its_folders_then_undone(lib, run, capsys):
    with MetadataCache(run.state) as cache:
        cache.snapshot(lib / ONE)
    assert run("Beyonce/4", "--apply", "--yes") == 0
    assert not (lib / "Beyonce").exists() and held(lib) == ["Moby/Play/01 Honey.m4a"]
    out = capsys.readouterr().out
    assert "deleted: 2" in out and "side files: 1" in out and "folders removed: 2" in out
    with MetadataCache(run.state) as cache:
        assert not list(cache.paths(lib))
    assert runs.recent(run.state, 1)[0]["command"] == "delete"
    assert undo(run, lib) == 0
    assert held(lib / "Beyonce/4") == ["01 T1.m4a", "02 T2.mp3", "folder.jpg"]


@pytest.mark.parametrize("name", ["notes.docx", "03 T3.ogg", "Extras/x.jpg"])
def test_folder_holding_anything_else_kept_with_its_side_files(lib, run, name):
    other = lib / "Beyonce/4" / name
    other.parent.mkdir(exist_ok=True)
    other.write_bytes(b"x")
    assert run("Beyonce/4", "--apply", "--yes") == 0
    assert held(lib / "Beyonce/4") == sorted([".DS_Store", name, "folder.jpg"])


def test_dry_run_tells_every_folder_the_pass_removes(lib, run, make_track, capsys):
    make_track(lib / "Beyonce/Loose.m4a", title="Loose", artist="Beyonce")
    (lib / "Beyonce/artist.jpg").write_bytes(b"x")
    run("Beyonce")
    out = capsys.readouterr().out
    assert "side files: 2" in out and "folders to remove: 2" in out
    assert run("Beyonce", "--apply", "--yes") == 0
    out = capsys.readouterr().out
    assert "side files: 2" in out and "folders removed: 2" in out


def test_number_of_tracks_typed_to_confirm(lib, run, answers):
    answers("y")
    assert run("Beyonce/4", "--apply") == EXIT_STOPPED
    answers()
    assert run("Beyonce/4", "--apply") == EXIT_STOPPED
    assert (lib / ONE).exists()
    answers("2")
    assert run("Beyonce/4", "--apply") == 0
    assert not (lib / ONE).exists()


def test_apply_outside_a_terminal_needs_yes(lib, run, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert run(ONE, "--apply") == 2
    assert "with --yes" in capsys.readouterr().out and (lib / ONE).exists()


@pytest.mark.parametrize("path", [".", "..", "Beyonce/.."])
def test_whole_library_refused(lib, run, path, capsys):
    before = held(lib)
    assert run(path, "--apply", "--yes") == 2
    assert "REFUSED  (the whole library)" in capsys.readouterr().out and held(lib) == before


def test_what_is_not_a_track_of_the_library_refused(lib, run, tmp_path, make_track, capsys):
    make_track(tmp_path / "Other/x.m4a", title="x")
    other = str(tmp_path / "Other/x.m4a")
    assert run(other, "Beyonce/4/folder.jpg", "Beyonce/4/09.m4a", "--apply", "--yes") == 2
    out = capsys.readouterr().out
    assert out.count("(not a track of the library)") == 2 and "(file missing)  Beyonce/4/09.m4a" in out
    assert (tmp_path / "Other/x.m4a").exists() and (lib / "Beyonce/4/folder.jpg").exists()


def test_track_changed_since_picked_refused(lib, tmp_path, capsys):
    seen = delete.stamp(lib / ONE)
    os.utime(lib / ONE, (1, 1))
    opts = delete.Options(root=lib, targets=[delete.Target(ONE, seen)], apply=True, state_dir=tmp_path / "s")
    assert delete.run(opts, Log()) == 2
    assert "changed since it was picked" in capsys.readouterr().out and (lib / ONE).exists()


def test_failed_move_leaves_the_track(lib, run, monkeypatch, capsys):
    def full(src, dst):
        shutil.copyfile(src, dst)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(shutil, "move", full)
    assert run("Beyonce/4", "--apply", "--yes") == 2
    assert "ERROR    (No space left on device)" in capsys.readouterr().out
    assert (lib / ONE).exists() and (lib / "Beyonce/4/folder.jpg").exists()
    assert not held(run.state / delete.TRASH)


def test_stop_leaves_the_tracks(lib, run, monkeypatch):
    monkeypatch.setattr(STOP, "is_set", lambda: True)
    assert run("Beyonce/4", "--apply", "--yes") == EXIT_STOPPED
    assert (lib / ONE).exists() and (lib / "Beyonce/4/folder.jpg").exists()


def test_locked(lib, run):
    with locked(run.state):
        assert run(ONE, "--apply", "--yes") == EXIT_LOCKED
    assert (lib / ONE).exists()


def test_trash_emptied_after_its_days(lib, run, capsys):
    assert delete.empty_trash(run.state, Log())
    run(ONE, "--apply", "--yes")
    [batch] = (run.state / delete.TRASH).iterdir()
    assert delete.empty_trash(run.state, Log()) and batch.exists()
    old = time.time() - (delete.TRASH_DAYS + 1) * 86400
    os.utime(batch, (old, old))
    with locked(run.state):
        assert not delete.empty_trash(run.state, Log())
    assert batch.exists()
    assert delete.empty_trash(run.state, Log()) and not batch.exists()
    assert "TRASH    emptied of 1 deletion older than 30 days" in capsys.readouterr().out
    assert undo(run, lib) == 2


def test_lyrion_asked_for_a_scan_once_tracks_are_deleted(run, lyrion_db, server):
    args = ["--yes", "--lyrion-db", str(lyrion_db), "--lyrion-root", "/music", "--lyrion-url", server.url,
            "--lyrion-rescan"]
    assert run(ONE, *args) == 0 and server.started == 0
    assert run("Beyonce/4/09.m4a", "--apply", *args) == 2 and server.started == 0
    assert run(ONE, "--apply", *args) == 0 and server.started == 1
