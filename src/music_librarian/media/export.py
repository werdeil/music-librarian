"""A track as a file to take away: an MP3 of a lossless track, its tags, cover and lyrics kept."""
from contextlib import suppress
from pathlib import Path

from mutagen import File as MFile
from mutagen.id3 import ID3
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4

from music_librarian.media import fields, tags, tool

BITRATE = "320k"
MAX_DRIFT = 0.5   # s, an MP3's padding included
KEPT = (*fields.FIELDS, fields.LYRICS, fields.REPLAYGAIN)


class ExportError(Exception):
    """The track could not be converted, or its MP3 does not match it."""


def is_lossless(path: Path):
    """Whether an MP3 of the track loses nothing already lost: a FLAC or ALAC file."""
    if path.suffix.lower() == ".flac":
        return True
    audio = MFile(path)
    return isinstance(audio, MP4) and audio.info.codec == "alac"


def to_mp3(src: Path, dst: Path, cover=None):
    """Write the track `src` as the MP3 `dst`, `cover` (JPEG bytes) embedded when it holds none.
    Raises ExportError."""
    done = tool.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src), "-map", "0:a:0",
                     "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", BITRATE, str(dst)],
                    tool.FILE_SECONDS)
    if done.returncode:
        raise ExportError(f"ffmpeg failed on {src.name}: {done.stderr.strip()[-300:]}")
    before, after = MFile(src).info.length, MP3(dst).info.length
    if abs(before - after) > MAX_DRIFT:
        raise ExportError(f"check failed on {src.name}: duration {before:.2f}s → {after:.2f}s")
    for field in KEPT:
        with suppress(fields.FieldError):   # a value its field no longer takes, such as a track "A1"
            values = fields.read_field(src, field)
            if values:
                fields.write(dst, field, values)
    cover = tags.read_cover(src) or cover
    if cover:
        tags.write_cover(dst, cover, "image/png" if cover.startswith(b"\x89PNG") else "image/jpeg")
    id3 = ID3(dst)
    id3.update_to_v23()   # what old car players read
    id3.save(dst, v2_version=3, v23_sep="; ")
