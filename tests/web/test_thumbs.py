import io
import os

from PIL import Image

from music_librarian.media import artwork
from music_librarian.web import thumbs


def cover(path, side):
    path.parent.mkdir(parents=True, exist_ok=True)
    out = io.BytesIO()
    Image.new("RGB", (side, side), (30, 30, 200)).save(out, "JPEG")
    path.write_bytes(out.getvalue())
    return path


def test_thumb_made_once_while_the_folder_jpg_stays(tmp_path, monkeypatch):
    jpg = cover(tmp_path / "Music/A/B/folder.jpg", 1000)
    state = tmp_path / "state"
    made = thumbs.thumb(state, "A/B", jpg)
    assert artwork.image_size(made) == ("jpeg", 400, 400)
    monkeypatch.setattr(artwork, "thumbnail", lambda *_: (b"again", "image/jpeg"))
    assert thumbs.thumb(state, "A/B", jpg) == made
    os.utime(jpg, ns=(1, 1))
    assert thumbs.thumb(state, "A/B", jpg) == b"again"


def test_small_folder_jpg_kept_as_is(tmp_path):
    jpg = cover(tmp_path / "Music/A/B/folder.jpg", 300)
    assert thumbs.thumb(tmp_path / "state", "A/B", jpg) == jpg.read_bytes()


def test_warm_makes_the_missing_and_drops_the_gone(tmp_path):
    root, state = tmp_path / "Music", tmp_path / "state"
    cover(root / "A/B/folder.jpg", 1000)
    (root / "A/C").mkdir(parents=True)
    gone = thumbs.path_of(state, "Old/Album")
    gone.parent.mkdir(parents=True)
    gone.write_bytes(b"old")
    thumbs.warm(root, state, ["A/B", "A/C"])
    assert sorted(p.name for p in (state / thumbs.FOLDER).iterdir()) == [thumbs.path_of(state, "A/B").name]
