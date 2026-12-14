"""releasetypes: the release types aligned with their validated list."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest

from music_librarian import releasetypes, scan
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.core.log import Log
from music_librarian.media import fields
from music_librarian.organize.undo import undo
from music_librarian.split.library import CreditOptions


def test_the_default_list_until_one_is_written(tmp_path):
    path = releasetypes.list_path(tmp_path)
    assert releasetypes.validated(path) == list(releasetypes.DEFAULT) and not path.exists()
    assert releasetypes.resolve(["EP"], releasetypes.load(path)) == "ep"
    releasetypes.add(path, "ep", "Extended Play")
    releasetypes.add(path, "Compilation")
    assert releasetypes.entries(path)[1] == ("ep", ["Extended Play"])
    assert releasetypes.validated(path)[-1] == "compilation"
    assert releasetypes.resolve(["extended-play"], releasetypes.load(path)) == "ep"
    releasetypes.remove(path, "ep", "Extended Play")
    releasetypes.remove(path, "compilation")
    assert releasetypes.entries(path)[1] == ("ep", []) and "compilation" not in releasetypes.validated(path)


def test_a_name_given_to_two_types_refused(tmp_path):
    path = releasetypes.list_path(tmp_path)
    path.write_text("ep: mini\nsingle: mini\n", encoding="utf-8")
    with pytest.raises(releasetypes.ReleaseTypeListError, match="already stands for"):
        releasetypes.load(path)
    assert releasetypes.mapping_of(path) is None


@pytest.fixture
def lib(tmp_path, make_track):
    root = tmp_path / "Music"
    for n, kind in enumerate(("Extended Play", "ep", "mixtape", None), 1):
        p = make_track(root / f"A/B/0{n} T{n}.m4a", title=f"T{n}", artist="A", album="B", track=n)
        if kind:
            fields.write(p, "releasetype", [kind])
    releasetypes.add(releasetypes.list_path(tmp_path / "state"), "ep", "extended play")
    scan.run(root, tmp_path / "state", Log())
    return root


def run(lib, tmp_path, log, apply=False):
    opts = CreditOptions(root=lib, apply=apply, state_dir=tmp_path / "state")
    return releasetypes.releasetypes_pass(opts, log)


def held(lib):
    return [fields.read(p)["releasetype"] for p in sorted(lib.rglob("*.m4a"))]


def test_dry_run_then_apply_then_undo(lib, tmp_path):
    lines = []
    assert run(lib, tmp_path, lines.append) == 0
    out = "\n".join(lines)
    assert 'TYPE     "extended play" → "ep"  A/B/01 T1.m4a' in out
    assert 'UNKNOWN  "mixtape" (1 track)  A/B' in out
    assert "unknown type: 1" in out and "without type: 1" in out and "tags to rewrite: 1" in out
    assert held(lib) == [["extended play"], ["ep"], ["mixtape"], []]
    assert run(lib, tmp_path, Log(), apply=True) == 0
    assert held(lib) == [["ep"], ["ep"], ["mixtape"], []]
    [journal] = (tmp_path / "state/journal").iterdir()
    undo(type("Args", (), {"undo": str(journal), "apply": True})(), lib, tmp_path / "state", Log())
    assert held(lib) == [["extended play"], ["ep"], ["mixtape"], []]


@pytest.fixture
def untyped(tmp_path, make_track):
    """Four albums: one typed in part, one of a MusicBrainz album type, one of Apple's suffix, one bare."""
    root = tmp_path / "Music"
    for n in (1, 2):
        p = make_track(root / f"A/Part/0{n} T.m4a", title=f"T{n}", artist="A", album="Part", track=n)
        if n == 1:
            fields.write(p, "releasetype", ["EP"])
    make_track(root / "A/Brainz/01 T.flac", title="T", artist="A", album="Brainz", track=1,
               extra={"MUSICBRAINZ_ALBUMTYPE": "album; live"})
    make_track(root / "A/Song - Single/01 Song.m4a", title="Song", artist="A", album="Song - Single", track=1)
    make_track(root / "A/Bare/01 T.m4a", title="T", artist="A", album="Bare", track=1)
    scan.run(root, tmp_path / "state", Log())
    return root


def kinds(root):
    return {p.parent.name: fields.read(p)["releasetype"] for p in sorted(root.rglob("*.*"))
            if p.suffix in (".m4a", ".flac")}


def test_an_album_takes_the_type_its_tracks_say_then_the_one_found_online(untyped, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: asked.append(len(snaps)) or ("single", "found"))
    lines = []
    assert run(untyped, tmp_path, lines.append) == 0
    out = "\n".join(lines)
    assert 'FILL     "ep" (1 track, its other tracks)  A/Part' in out
    assert 'FILL     "live" (1 track, MusicBrainz album type)  A/Brainz' in out
    assert 'FILL     "single" (1 track, its title)  A/Song - Single' in out
    assert "albums to look up: 1" in out and "estimated time" in out and not asked
    assert run(untyped, tmp_path, lines.append, apply=True) == 0
    assert asked == [1]
    assert kinds(untyped) == {"Part": ["ep"], "Brainz": ["live"], "Song - Single": ["single"],
                              "Bare": ["single"]}


def test_an_album_found_nowhere_is_left_without_type(untyped, tmp_path, monkeypatch):
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: ("", "unavailable"))
    lines = []
    assert run(untyped, tmp_path, lines.append, apply=True) == 0
    assert "OFFLINE  edition providers unreachable  A/Bare" in lines
    assert "without type: 1" in "\n".join(lines) and kinds(untyped)["Bare"] == []


def test_a_type_outside_the_list_is_not_filled(untyped, tmp_path, monkeypatch):
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: ("remix", "found"))
    (tmp_path / "state" / releasetypes.FILE).write_text("album\nep\nsingle\n", encoding="utf-8")
    lines = []
    assert run(untyped, tmp_path, lines.append, apply=True) == 0
    out = "\n".join(lines)
    assert 'UNLISTED "remix" (found online, not in the list)  A/Bare' in out
    assert 'UNLISTED "live" (MusicBrainz album type, not in the list)  A/Brainz' in out
    assert kinds(untyped)["Bare"] == [] and kinds(untyped)["Brainz"] == []


def test_the_answers_applied_look_nothing_up(untyped, tmp_path, monkeypatch):
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: pytest.fail("looked up"))
    lines = []
    assert releasetypes.run(CreditOptions(root=untyped, apply=True, state_dir=tmp_path / "state"),
                            lines.append) == 0
    assert "without type: 1" in "\n".join(lines) and kinds(untyped)["Bare"] == []


def test_a_stop_leaves_the_albums_left_for_the_next_pass(untyped, tmp_path, monkeypatch):
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: STOP.set() or ("album", "found"))
    lines = []
    assert run(untyped, tmp_path, lines.append, apply=True) == EXIT_STOPPED
    assert "STOP     requested: 1 album left to look up on the next pass" in lines
    assert kinds(untyped)["Bare"] == [] and kinds(untyped)["Part"] == ["ep"]
