"""enrich.genres: genres aligned with the validated list."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
import os
from collections import Counter

import pytest

from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.enrich import genres
from music_librarian.core.state import state_path
from music_librarian.media import metadata_cache, tags
from music_librarian.media.metadata_cache import MetadataCache

LIST = """\
# validated genres
Rock
Rap / Hip-hop / RnB: hip hop, rap, r&b
Électronique: electronic, electronica
Chanson Française
"""


@pytest.fixture
def genre_list(tmp_path, monkeypatch):
    """The validated list, in the state folder."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("MUSIC_LIBRARIAN_STATE", str(state))
    p = state / "genres.txt"
    p.write_text(LIST, encoding="utf-8")
    return p


@pytest.fixture
def album(tmp_path, make_track):
    """One track per format, each with the genre given by `tag`."""
    d = tmp_path / "Musique" / "Artiste" / "Album"

    def tag(*values):
        out = []
        for i, ext in enumerate((".m4a", ".mp3", ".flac"), 1):
            p = make_track(d / f"0{i} Titre{ext}", title="Titre", artist="Artiste", album="Album")
            if values:
                tags.write_genre(str(p), values[0])
            os.utime(p, (1_000_000_000, 1_000_000_000))
            out.append(p)
        return d, out
    return tag


def run(*targets, dry=False):
    return genres.main([*map(str, targets), *(["--dry-run"] if dry else [])])


@pytest.mark.parametrize("value, expected", [
    ("rock", "Rock"), ("ROCK", "Rock"), ("Hip-Hop", "Rap / Hip-hop / RnB"),
    ("Rap / Hip-Hop / RnB", "Rap / Hip-hop / RnB"), ("R&B", "Rap / Hip-hop / RnB"),
    ("electronique", "Électronique"), ("chanson francaise", "Chanson Française"),
    ("Electronica/Dance", "Électronique"), ("Shoegaze; Rock", "Rock"), ("Shoegaze", None),
])
def test_resolve(genre_list, value, expected):
    assert genres.resolve([value], genres.load(genre_list)) == expected


def test_alias_claimed_twice(tmp_path):
    p = tmp_path / "genres.txt"
    p.write_text("Rock: hard rock\nRock Dur: Hard-Rock\n", encoding="utf-8")
    with pytest.raises(genres.GenreListError, match="already stands for"):
        genres.load(p)


def test_retagged_with_mtime_kept(genre_list, album, capsys):
    d, tracks = album("hip hop")
    assert run(d) == 0
    assert all(tags.read_genres(str(t)) == ["Rap / Hip-hop / RnB"] for t in tracks)
    assert os.stat(tracks[0]).st_mtime == 1_000_000_001
    out = capsys.readouterr().out
    assert 'GENRE    Artiste/Album  "hip hop" → "Rap / Hip-hop / RnB" (3 tracks)' in out
    assert "re-tagged: 3" in out


def test_already_aligned_left_alone(genre_list, album, capsys):
    d, tracks = album("Rock")
    assert run(d) == 0
    assert os.stat(tracks[0]).st_mtime == 1_000_000_000
    assert "re-tagged:" not in capsys.readouterr().out


def test_unknown_kept_and_reported(genre_list, album, capsys):
    d, tracks = album("Shoegaze")
    assert run(d) == 0
    assert tags.read_genres(str(tracks[0])) == ["Shoegaze"]
    out = capsys.readouterr().out
    assert 'UNKNOWN  Artiste/Album  "Shoegaze" (3 tracks)' in out and "unknown genre: 3" in out


def test_without_genre_reported(genre_list, album, capsys):
    d, _ = album()
    assert run(d) == 0
    out = capsys.readouterr().out
    assert "NOGENRE  Artiste/Album  (3 tracks)" in out and "without genre: 3" in out


def test_dry_run_writes_nothing(genre_list, album, capsys):
    d, tracks = album("rock")
    assert run(d, dry=True) == 0
    assert tags.read_genres(str(tracks[0])) == ["rock"]
    assert 'WOULD    Artiste/Album  "rock" → "Rock"' in capsys.readouterr().out


def test_no_list_does_nothing(genre_list, album, capsys):
    genre_list.unlink()
    d, tracks = album("rock")
    assert run(d) == 0
    assert tags.read_genres(str(tracks[0])) == ["rock"]
    assert "SKIPPED  no genre list" in capsys.readouterr().out


def test_write_failure_reported(genre_list, album, capsys, monkeypatch):
    d, _ = album("rock")

    def broken(path, genre):
        raise tags.GenreTagError("damaged header")

    monkeypatch.setattr(tags, "write_genre", broken)
    assert run(d) == 2
    out = capsys.readouterr().out
    assert out.count("damaged header") == 3 and "failed: 3" in out


def test_stop_between_albums(genre_list, album, capsys):
    d, tracks = album("rock")
    STOP.set()
    assert run(d) == EXIT_STOPPED
    assert tags.read_genres(str(tracks[0])) == ["rock"]


def test_second_pass_reads_from_cache(genre_list, album, monkeypatch, capsys):
    d, _ = album("rock")
    assert run(d, dry=True) == 0
    monkeypatch.setattr(tags, "read_snapshot", lambda path: pytest.fail(f"{path} read again"))
    assert run(d, dry=True) == 0
    assert capsys.readouterr().out.count('"rock" → "Rock" (3 tracks)') == 2


def test_retagged_tracks_read_back_into_the_cache(genre_list, album):
    d, _ = album("rock")
    assert run(d) == 0
    with MetadataCache(state_path()) as cache:
        assert [metadata_cache.genres(snap) for _, snap in cache.cached(d)] == [["Rock"]] * 3


def test_list_edited_and_taken_back(tmp_path):
    path = tmp_path / "genres.txt"
    path.write_text("# comment\nRock: hard rock\nJazz\n", encoding="utf-8")
    genres.add_to_list(path, "rock", "Rock, Pop")
    genres.add_to_list(path, "Jazz", "Bebop")
    genres.add_to_list(path, "Zydeco")
    assert path.read_text(encoding="utf-8") == "# comment\nRock: hard rock, Rock  Pop\nJazz: Bebop\nZydeco\n"
    assert genres.load(path)[genres.key("rock pop")] == "Rock"
    genres.remove_from_list(path, "Rock", "Rock, Pop")
    genres.remove_from_list(path, "Jazz", "Bebop")
    genres.remove_from_list(path, "Zydeco")
    assert path.read_text(encoding="utf-8") == "# comment\nRock: hard rock\nJazz\n"


def test_seeded_with_the_library_genres(tmp_path):
    path = tmp_path / "genres.txt"
    names = Counter({"Hip Hop": 1, "hip-hop": 5, "Rock": 2, "Rock, Pop": 1, "-": 1})
    assert genres.seed(path, names) == 3
    assert [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("#")] == \
        ["hip-hop", "Rock", "Rock  Pop"]
    assert genres.resolve(["Hip Hop"], genres.load(path)) == "hip-hop"
    assert genres.resolve(["Rock, Pop"], genres.load(path)) == "Rock  Pop"


def test_seed_keeps_a_list_there(genre_list):
    assert genres.seed(genre_list, Counter({"Zydeco": 1})) == 0
    assert genre_list.read_text(encoding="utf-8") == LIST


def test_checked_as_text():
    text = "# comment\nRock: hard rock, metal\nMetal\n: orphan\nRock Dur: Hard-Rock\nRock\n"
    assert genres.check(text) == [(3, "taken", {"name": "Metal", "genre": "Rock", "line": 2}),
                                  (4, "unreadable", {}),
                                  (5, "taken", {"name": "Hard-Rock", "genre": "Rock", "line": 2})]
    assert genres.mapping_of(text)[genres.key("metal")] == "Rock"
    added = genres.add_to_lines(["Pop", "Rock: metal"], "Rock", "hard rock")
    assert added == ["Pop", "Rock: metal, hard rock"]
