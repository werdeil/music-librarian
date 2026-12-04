"""The PHYSICAL marker and the dashboard's answers (physical/marks.py)."""
from music_librarian.physical import marks
from music_librarian.physical.matching import album_key, pair_key


def test_marker_added_and_removed_as_a_word():
    assert marks.with_marker([]) == ["PHYSICAL"]
    assert marks.with_marker(["Bought in 2004"]) == ["Bought in 2004 PHYSICAL"]
    assert marks.with_marker(["x PHYSICAL"]) == ["x PHYSICAL"]
    assert marks.without_marker(["Bought in 2004 PHYSICAL"]) == ["Bought in 2004"]
    assert marks.without_marker(["PHYSICAL"]) == []
    assert marks.without_marker(["a PHYSICAL b"]) == ["a b"]
    assert not marks.marked(["PHYSICALLY", "physical"]) and marks.marked(["x", "PHYSICAL"])


def test_answers_kept_and_taken_back(tmp_path):
    assert marks.load(tmp_path) == {"answers": {}, "links": {}}
    marks.update(tmp_path, "answers", {"5\tradiohead\tok computer": False, "x": "not a bool"})
    assert marks.load(tmp_path)["answers"] == {"5\tradiohead\tok computer": False}
    marks.update(tmp_path, "answers", {"5\tradiohead\tok computer": None})
    assert marks.load(tmp_path)["answers"] == {}
    marks.update(tmp_path, "links", {"7": "Daft Punk/Homework", "8": "", "9": 3})
    assert marks.load(tmp_path)["links"] == {"7": "Daft Punk/Homework", "8": ""}


def test_answers_as_text_and_back():
    held = {"answers": {pair_key("22", album_key("Radiohead", "OK Computer OKNOTOK")): True,
                        pair_key("33", album_key("Muse", "Origin of Symmetry (Remix)")): False},
            "links": {"44": "Air/Premiers Symptomes", "55": ""}}
    text = marks.as_text(held, {"22": "Radiohead – OK Computer (CD, 1997)"})
    assert text.startswith(marks.HEADER)
    assert "\n# Radiohead – OK Computer (CD, 1997)\n22 = radiohead — ok computer oknotok\n" in text
    assert "\n33 != muse — origin of symmetry (remix)\n" in text
    assert "\n44 -> Air/Premiers Symptomes\n" in text and "\n55 ->\n" in text
    assert not marks.check(text, {"Air/Premiers Symptomes"})
    assert marks.from_text(text) == held
    assert marks.from_text("22 = Radiohead — OK Computer OKNOTOK\n")["answers"] == {
        pair_key("22", album_key("Radiohead", "OK Computer OKNOTOK")): True}


def test_answers_checked_as_text():
    text = ("22 = radiohead — ok computer\n22 != radiohead — ok computer\n22 = radiohead — ok computer\n"
            "Radiohead — OK Computer\n33 = muse\n44 -> Air/Moon\n44 -> Air/Moon\n44 -> Air/Other\n")
    assert marks.check(text, {"Air/Moon"}) == [
        (2, "twice", {"name": "22", "line": 1, "other": "22 = radiohead — ok computer"}),
        (4, "unreadable", {}), (5, "unreadable", {}),
        (8, "twice", {"name": "44", "line": 6, "other": "44 -> Air/Moon"})]
    assert marks.check("44 -> Air/Other\n55 ->\n", {"Air/Moon"}) == [(1, "folder", {"value": "Air/Other"})]
    assert not marks.check("44 -> Air/Other\n")
