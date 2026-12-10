"""What the dashboard's pages share (web/common.py)."""
from music_librarian.web import common


def lines(path):
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_read_kept_until_the_file_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "RACY", 0)
    path = tmp_path / "answers.txt"
    assert common.read_kept(path, lines) == []
    path.write_text("a\n", encoding="utf-8")
    first = common.read_kept(path, lines)
    assert first == ["a"] and common.read_kept(path, lines) is first
    path.write_text("bb\n", encoding="utf-8")
    assert common.read_kept(path, lines) == ["bb"]
    path.unlink()
    assert common.read_kept(path, lines) == []


def test_read_kept_reads_again_a_file_just_written(tmp_path):
    path = tmp_path / "answers.txt"
    path.write_text("a\n", encoding="utf-8")
    first = common.read_kept(path, lines)
    assert common.read_kept(path, lines) is not first
