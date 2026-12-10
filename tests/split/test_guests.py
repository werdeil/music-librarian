"""split.guests: the tracks whose guests in the title are kept as they are, in a text file."""
from music_librarian.split import guests


def test_a_track_kept_is_held_whatever_its_case_accents_and_separators(tmp_path):
    assert not guests.Kept(tmp_path).holds("Beyoncé; Jay-Z", "Drunk in Love (feat. JAY Z)")
    guests.keep(tmp_path, guests.artist_of(["Beyoncé;Jay-Z"]), "Drunk in Love (feat. JAY Z)")
    text = (tmp_path / guests.FILE).read_text(encoding="utf-8")
    assert text.startswith("# ") and text.splitlines()[-1] == "Beyoncé; Jay-Z — Drunk in Love (feat. JAY Z)"
    kept = guests.Kept(tmp_path)
    assert kept.holds("BEYONCE ; jay-z", "drunk in love  (feat. jay z)")
    assert not kept.holds("Beyoncé", "Drunk in Love (feat. JAY Z)")
    assert not kept.holds("Beyoncé; Jay-Z", "Drunk in Love (feat. JAY Z) [Live]")


def test_kept_twice_written_once_then_released(tmp_path):
    guests.keep(tmp_path, "A", "Song — Edit (feat. B)")
    guests.keep(tmp_path, "a", "song - edit (feat. b)")
    text = (tmp_path / guests.FILE).read_text(encoding="utf-8")
    assert text.count("Song") == 1 and "A — Song - Edit (feat. B)" in text
    guests.release(tmp_path, "A", "Song — Edit (feat. B)")
    assert not guests.Kept(tmp_path).holds("A", "Song - Edit (feat. B)")
    assert (tmp_path / guests.FILE).read_text(encoding="utf-8").startswith("# ")


def test_lines_written_by_hand(tmp_path):
    (tmp_path / guests.FILE).write_text("# a comment\nnot a track\nMoby — Porcelain (feat. X)\n"
                                        "A — B — C\n — Title\n", encoding="utf-8")
    assert guests.entries(tmp_path) == [("Moby", "Porcelain (feat. X)")]
    assert guests.Kept(tmp_path).holds("moby", "porcelain (feat. x)")
    assert guests.check((tmp_path / guests.FILE).read_text(encoding="utf-8")) == [
        (2, "unreadable", {}), (4, "unreadable", {}), (5, "unreadable", {})]
