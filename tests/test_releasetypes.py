"""releasetypes: the release types aligned with their validated list."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest

from music_librarian import releasetypes, scan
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
