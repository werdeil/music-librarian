"""Read music metadata and embed lyrics, cover art or ReplayGain into a file's tags.

Works on the audio files via mutagen; Lyrion picks changes up on its next scan.
Lyrics are stored as plain text (LRC timestamps stripped), cover art as the bytes
handed in, never re-encoded.
"""

import hashlib
import os
import re

import mutagen
from mutagen.id3 import APIC, COMM, ID3, TDOR, TXXX, UFID, USLT, Frames
from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC, Picture
from mutagen.easymp4 import EasyMP4Tags
from mutagen.mp4 import MP4, AtomDataType, MP4Cover, MP4FreeForm, MP4Tags
from mutagen.mp3 import MP3
from mutagen.aiff import AIFF
from mutagen.wave import WAVE
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus

from music_librarian.core.files import AUDIO_EXT
from music_librarian.media import artwork
from music_librarian.media.atoms import leading_mdat

# the library's formats, plus the other ones these functions can tag
MUSIC_EXTENSIONS = AUDIO_EXT | {".ogg", ".opus", ".mp4", ".aiff", ".aif", ".wav"}

# LRC timing tags: line timestamps [mm:ss.xx], enhanced word timestamps
# <mm:ss.xx>, and metadata lines like [ar:...] / [length:...].
_LINE_TS = re.compile(r"\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]")
_WORD_TS = re.compile(r"<\d{1,2}:\d{2}(?:[.:]\d{1,3})?>")
_META_LINE = re.compile(r"^\[[a-zA-Z#]+:.*\]$")


class LyricsTagError(Exception):
    """A user-facing failure while reading or writing tags."""


class CoverTagError(Exception):
    """A user-facing failure while reading or writing cover art."""


class ReplayGainTagError(Exception):
    """A user-facing failure while reading or writing ReplayGain."""


class GenreTagError(Exception):
    """A user-facing failure while writing the genre."""


class DateTagError(Exception):
    """A user-facing failure while reading or writing the dates other than the year."""


class ForeignTagError(Exception):
    """A user-facing failure while reading or writing the tags other tools leave."""


def lrc_to_plain(text):
    """Strip LRC line/word timestamps and metadata lines, leaving plain text."""
    lines = []
    for line in text.splitlines():
        if _META_LINE.match(line.strip()):
            continue
        line = _WORD_TS.sub("", _LINE_TS.sub("", line)).strip()
        lines.append(line)
    return "\n".join(lines).strip()


def is_music_file(path):
    """True if the path's extension is one we know how to tag."""
    return os.path.splitext(path)[1].lower() in MUSIC_EXTENSIONS


def read_genres(path):
    """The non-empty values of the file's genre tag, or [] if it has none or is unreadable."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        return []
    if audio is None:
        return []
    return [v.strip() for v in audio.get("genre", []) if v.strip()]


def write_genre(path, genre):
    """Replace every genre of `path` with `genre`. Raises GenreTagError on failure."""
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            raise GenreTagError("unrecognised file format")
        if audio.tags is None:
            audio.add_tags()
        audio["genre"] = [genre]
        audio.save()
    except GenreTagError:
        raise
    except Exception as exc:
        raise GenreTagError(f"write failed: {exc}") from exc


def _read_lyrics(audio):
    """Return the existing lyrics tag of an opened mutagen file, or None."""
    if isinstance(audio, (MP3, AIFF, WAVE)):
        if audio.tags is None:
            return None
        frames = audio.tags.getall("USLT")
        return str(frames[0].text) if frames else None
    if isinstance(audio, MP4):
        values = audio.get("\xa9lyr")
        return values[0] if values else None
    if isinstance(audio, (FLAC, OggVorbis, OggOpus)):
        values = audio.get("LYRICS") or audio.get("UNSYNCEDLYRICS")
        return values[0] if values else None
    return None


def read_lyrics(path):
    """The lyrics tag of `path`, or None."""
    audio = mutagen.File(path)
    return None if audio is None else _read_lyrics(audio)


def has_lyrics(path):
    """True if the file already carries a non-empty lyrics tag."""
    audio = mutagen.File(path)
    if audio is None:
        return False
    return bool(_read_lyrics(audio))


def write_lyrics(path, text):
    """Write plain-text `text` into the lyrics tag of `path`.

    Raises LyricsTagError on unrecognised/unsupported format or write failure.
    """
    if not text:
        raise LyricsTagError("empty lyrics")

    audio = mutagen.File(path)
    if audio is None:
        raise LyricsTagError("unrecognised file format")

    if isinstance(audio, (MP3, AIFF, WAVE)):
        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall("USLT")
        audio.tags.add(USLT(encoding=3, lang="eng", desc="", text=text))
    elif isinstance(audio, MP4):
        audio["\xa9lyr"] = text
    elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
        audio["LYRICS"] = text
    else:
        raise LyricsTagError("unsupported format for lyrics")

    try:
        audio.save()
    except Exception as exc:
        raise LyricsTagError(f"write failed: {exc}") from exc


def clear_lyrics(path):
    """Remove the lyrics tag from `path`, returning True if one was removed.

    A no-op (returns False) when the file carries no lyrics tag. Raises
    LyricsTagError on unrecognised/unsupported format or save failure.
    """
    audio = mutagen.File(path)
    if audio is None:
        raise LyricsTagError("unrecognised file format")

    if not _read_lyrics(audio):
        return False

    if isinstance(audio, (MP3, AIFF, WAVE)):
        audio.tags.delall("USLT")
    elif isinstance(audio, MP4):
        audio.pop("\xa9lyr", None)
    elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
        audio.pop("LYRICS", None)
        audio.pop("UNSYNCEDLYRICS", None)
    else:
        raise LyricsTagError("unsupported format for lyrics")

    try:
        audio.save()
    except Exception as exc:
        raise LyricsTagError(f"clear failed: {exc}") from exc
    return True


def read_cover(path):
    """Return the raw bytes of the file's embedded cover art, or None.

    The first picture found wins, which is what players show. Returns None for
    an unreadable file or a format that carries no artwork.
    """
    try:
        audio = mutagen.File(path)
    except Exception:
        return None
    return _cover(audio)


def _cover(audio):
    if audio is None or audio.tags is None:
        return None
    if isinstance(audio, (MP3, AIFF, WAVE)):
        frames = audio.tags.getall("APIC")
        return bytes(frames[0].data) if frames else None
    if isinstance(audio, MP4):
        covers = audio.tags.get("covr")
        return bytes(covers[0]) if covers else None
    if isinstance(audio, FLAC):
        return bytes(audio.pictures[0].data) if audio.pictures else None
    return None


def write_cover(path, data, mime="image/jpeg"):
    """Replace the cover art of `path` with `data`, the raw image bytes.

    Any existing artwork is dropped first, so a file ends up with exactly one
    picture. Raises CoverTagError on unrecognised/unsupported format or write
    failure. Embedding usually rewrites the whole file.
    """
    if not data:
        raise CoverTagError("empty cover")

    audio = mutagen.File(path)
    if audio is None:
        raise CoverTagError("unrecognised file format")
    if audio.tags is None:
        audio.add_tags()

    if isinstance(audio, (MP3, AIFF, WAVE)):
        audio.tags.delall("APIC")
        audio.tags.add(APIC(encoding=0, mime=mime, type=3, desc="", data=data))
    elif isinstance(audio, MP4):
        fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        audio.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
    elif isinstance(audio, FLAC):
        picture = Picture()
        picture.type = 3
        picture.mime = mime
        picture.data = data
        audio.clear_pictures()
        audio.add_picture(picture)
    else:
        raise CoverTagError("unsupported format for cover art")

    try:
        audio.save()
    except Exception as exc:
        raise CoverTagError(f"write failed: {exc}") from exc


# Same fields and value formats as the tags r128gain wrote across the library.
# Other taggers vary the case of the names, so they are matched without it.
def _rg_keys(audio):
    """(gain key, peak key) for the file's tag format, or None if unsupported."""
    if isinstance(audio, MP3):
        return "TXXX:REPLAYGAIN_TRACK_GAIN", "TXXX:REPLAYGAIN_TRACK_PEAK"
    if isinstance(audio, MP4):
        return "----:com.apple.iTunes:replaygain_track_gain", "----:com.apple.iTunes:replaygain_track_peak"
    if isinstance(audio, FLAC):
        return "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK"
    return None


def has_replaygain(path):
    """True if the file carries a track gain, whatever the case of its name."""
    try:
        audio = mutagen.File(path)
    except Exception:
        return False
    return _has_replaygain(audio)


def _has_replaygain(audio):
    if audio is None or audio.tags is None or not _rg_keys(audio):
        return False
    gain = _rg_keys(audio)[0].lower()
    return any(k.lower() == gain for k in audio.tags.keys())


def write_replaygain(path, gain, peak):
    """Write the track gain (dB) and sample peak (0 to 1) into `path`.

    Fields of the same name in another case are replaced. Raises
    ReplayGainTagError on unreadable/unsupported format or write failure.
    """
    try:
        audio = mutagen.File(path)
        if audio is None or not _rg_keys(audio):
            raise ReplayGainTagError("unsupported format for ReplayGain")
        if audio.tags is None:
            audio.add_tags()
        gain_key, peak_key = _rg_keys(audio)
        for key in list(audio.tags.keys()):
            if key.lower() in (gain_key.lower(), peak_key.lower()):
                del audio.tags[key]
        gain_text = f"{gain:.2f} dB"
        if isinstance(audio, MP3):
            for key, text in ((gain_key, gain_text), (peak_key, f"{peak:.6f}")):
                audio.tags.add(TXXX(encoding=0, desc=key[len("TXXX:"):], text=text))
        elif isinstance(audio, MP4):
            audio.tags[gain_key] = MP4FreeForm(gain_text.encode())
            audio.tags[peak_key] = MP4FreeForm(f"{peak:.6f}".encode())
        else:
            audio[gain_key] = gain_text
            audio[peak_key] = f"{peak:.8f}"
        audio.save()
    except ReplayGainTagError:
        raise
    except Exception as exc:
        raise ReplayGainTagError(f"write failed: {exc}") from exc


_MP4_FREEFORM = "----:com.apple.iTunes:"


def _rg_names(audio):
    """{tag key: name} of every REPLAYGAIN_* tag of an MP3, MP4 or FLAC file, whatever its case."""
    if audio is None or audio.tags is None or not _rg_keys(audio):
        return {}
    prefix = "TXXX:" if isinstance(audio, MP3) else _MP4_FREEFORM if isinstance(audio, MP4) else ""
    return {k: k[len(prefix):] for k in audio.tags.keys()
            if k.startswith(prefix) and k[len(prefix):].lower().startswith("replaygain_")}


def read_replaygain(path):
    """[(name, value)] of every REPLAYGAIN_* tag of `path` (track and album gain and peak), by name."""
    return replaygain_of(mutagen.File(path))


def lyrics_of(audio):
    """The lyrics tag of an opened mutagen file, or None."""
    return _read_lyrics(audio)


def replaygain_of(audio):
    """read_replaygain() of an opened mutagen file."""
    out = []
    for key, name in _rg_names(audio).items():
        values = audio.tags[key].text if isinstance(audio, MP3) else audio.tags[key]
        value = values[0] if values else ""
        out.append((name, value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)))
    return sorted(out, key=lambda pair: pair[0].lower())


def replace_replaygain(path, pairs):
    """Remove every REPLAYGAIN_* tag of `path`, then write `pairs` [(name, value)] as they are.
    Raises ReplayGainTagError."""
    try:
        audio = mutagen.File(path)
        if audio is None or not _rg_keys(audio):
            raise ReplayGainTagError("unsupported format for ReplayGain")
        if audio.tags is None:
            audio.add_tags()
        for key in _rg_names(audio):
            del audio.tags[key]
        for name, value in pairs:
            if isinstance(audio, MP3):
                audio.tags.add(TXXX(encoding=3, desc=name, text=value))
            elif isinstance(audio, MP4):
                audio.tags[_MP4_FREEFORM + name] = MP4FreeForm(value.encode())
            else:
                audio[name] = value
        audio.save()
    except ReplayGainTagError:
        raise
    except Exception as exc:
        raise ReplayGainTagError(f"write failed: {exc}") from exc


# the dates other than the year: a FLAC tag, an MP4 freeform or a TXXX of these names, TDOR and TRDA,
# and a FLAC YEAR beside a DATE
_OTHER_DATES = {"originaldate", "originalyear", "recordingdate"}


def _other_date_keys(audio):
    """{name as other_dates() shows it: the key it is held under} in the opened file `audio`."""
    t = audio.tags
    if t is None:
        return {}
    if isinstance(audio, MP4):
        return {k[len(_MP4_FREEFORM):]: k for k in t.keys()
                if k.startswith(_MP4_FREEFORM) and k[len(_MP4_FREEFORM):].lower() in _OTHER_DATES}
    if isinstance(audio, MP3):
        return {k: k for k in t.keys()
                if k == "TDOR" or (k.startswith("TXXX:") and k[5:].lower() in _OTHER_DATES)}
    if isinstance(audio, FLAC):
        names = {k.lower() for k in t.keys()}
        return {k: k for k in names if k in _OTHER_DATES or (k == "year" and "date" in names)}
    return None


def _other_date_values(audio, key):
    if isinstance(audio, MP4):
        return _freeform_text(audio.tags[key])
    if isinstance(audio, MP3):
        return [str(v) for v in audio.tags[key].text]
    return list(audio.tags[key])


def other_dates(path):
    """["NAME=value"] of the dates `path` holds besides the year, by name: TDOR, TXXX:<name> and
    TRDA in MP3, the freeform name in MP4, the tag's in FLAC. Raises DateTagError."""
    audio = mutagen.File(path)
    keys = None if audio is None else _other_date_keys(audio)
    if keys is None:
        raise DateTagError("unsupported format for dates")
    out = [f"{name}={v}" for name, key in keys.items() for v in _other_date_values(audio, key) if v.strip()]
    if isinstance(audio, MP3) and audio.tags is not None and audio.tags.version < (2, 4, 0):
        out += [f"TRDA={v}" for f in _untranslated(path).getall("TRDA") for v in f.text if str(v).strip()]
    return sorted(out, key=str.lower)


def replace_other_dates(path, pairs):
    """Remove every date other_dates() reads from `path`, then write `pairs` [(name, value)] back.
    TRDA cannot be written back, ID3v2.4 having no such frame: the rest is, then DateTagError raised."""
    try:
        audio = mutagen.File(path)
        keys = None if audio is None else _other_date_keys(audio)
        if keys is None:
            raise DateTagError("unsupported format for dates")
        if audio.tags is None:
            audio.add_tags()
        for key in keys.values():
            del audio.tags[key]
        lost = [value for name, value in pairs if name == "TRDA"]
        held = {}
        for name, value in pairs:
            if name != "TRDA":
                held.setdefault(name, []).append(value)
        for name, values in held.items():
            _write_other_date(audio, name, values)
        audio.save()
    except DateTagError:
        raise
    except Exception as exc:
        raise DateTagError(f"write failed: {exc}") from exc
    if lost:
        raise DateTagError(f"TRDA {', '.join(lost)} cannot be written back: ID3v2.4 has no such frame")


def _write_other_date(audio, name, values):
    bare = name[5:] if name.startswith("TXXX:") else name
    flac_year = name == "year" and isinstance(audio, FLAC)
    if bare.lower() not in _OTHER_DATES and name != "TDOR" and not flac_year:
        raise DateTagError(f"not a date other than the year: {name!r}")
    if isinstance(audio, MP3):
        audio.tags.add(TDOR(encoding=3, text=values) if name == "TDOR"
                       else TXXX(encoding=3, desc=bare, text=values))
    elif isinstance(audio, MP4):
        audio.tags[_MP4_FREEFORM + name] = [MP4FreeForm(v.encode()) for v in values]
    else:
        audio[name] = values


def _mp4_compilation(tags, key):
    cpil = tags.get("cpil")
    if isinstance(cpil, list):
        cpil = cpil[0] if cpil else False
    if not cpil:
        raise KeyError(key)
    return ["1"]


# mutagen's easy MP4 view has no compilation flag nor composer, which organize and split read
if "compilation" not in EasyMP4Tags.Get:
    EasyMP4Tags.RegisterKey("compilation", getter=_mp4_compilation)
if "composer" not in EasyMP4Tags.Get:
    EasyMP4Tags.RegisterTextKey("composer", "\xa9wrt")

# lyrics and embedded pictures are kept as a flag and a hash, never as text
_BULKY = {"lyrics", "unsyncedlyrics", "metadata_block_picture", "coverart"}
# the names the library's own fields are read under: a freeform or TXXX tag never fills one
_OWN = {"title", "artist", "albumartist", "album artist", "album", "tracknumber", "tracktotal",
        "totaltracks", "discnumber", "disctotal", "totaldiscs", "discsubtitle", "setsubtitle",
        "grouping", "date", "year", "genre", "composer", "compilation", "musicbrainz_albumartistid",
        "musicbrainz_artistid"}


def _written_by(easy_set, blank):
    """The frames or atoms the setters of an easy view write."""
    out = set()
    for key, setter in easy_set.items():
        tags = blank()
        try:
            setter(tags, key, ["1"])
        except Exception:
            continue
        out |= set(tags.keys())
    return out


_EASY_ATOMS = _written_by(EasyMP4Tags.Set, MP4Tags)
_EASY_FRAMES = _written_by(EasyID3.Set, ID3)


def _freeform_text(values):
    out = []
    for v in values:
        try:
            out.append(bytes(v).decode("utf-8"))
        except UnicodeDecodeError:
            pass
    return out


def _untranslated(path):
    try:
        return ID3(path, translate=False)
    except Exception:
        return ID3()


def _raw_tags(path, audio):
    """{name: [values]} of the freeform MP4 atoms and the MP3 TXXX, TRDA and COMM frames the easy
    view leaves out, each under its name in lower case, TRDA as "trda", COMM without a description as
    "comment"."""
    found = []
    if isinstance(audio, MP4) and audio.tags:
        found = [(key.split(":", 2)[2], _freeform_text(values)) for key, values in audio.tags.items()
                 if key.startswith("----:") and key not in _EASY_ATOMS and key.count(":") >= 2]
    elif isinstance(audio, MP3) and audio.tags:
        found = [(frame.desc, [str(v) for v in frame.text]) for key, frame in audio.tags.items()
                 if key.startswith("TXXX:") and key not in _EASY_FRAMES]
        found += [("comment", [str(v) for v in f.text]) for f in audio.tags.getall("COMM") if not f.desc]
        if audio.tags.version < (2, 4, 0):   # mutagen drops TRDA when it reads a tag as ID3v2.4
            found += [("trda", [str(v) for v in f.text]) for f in _untranslated(path).getall("TRDA")]
    out = {}
    for name, values in found:
        name, values = name.lower(), [v for v in values if v.strip()]
        if name and name not in _OWN and name not in _BULKY and values:
            out.setdefault(name, []).extend(values)
    return out


def read_snapshot(path):
    """Everything the tools check in one read, or None if the file is unreadable.

    {"tags": {easy key, or the lower-case name of a freeform MP4 or TXXX tag: [str]},
     "duration": seconds or None, "lyrics": bool, "replaygain": bool,
     "cover": SHA-1 hex of the embedded cover or None,
     "artwork": artwork.measure() of the embedded cover or None,
     "leading_mdat": bool, true for an MP4 file whose moov atom comes after mdat}
    """
    return read(path)[0]


def tag_names(audio):
    """The names of the tags `audio` holds, without their values, sorted: an MP4 atom, an ID3 frame with
    its owner, description and language (TXXX:MusicBrainz Album Id, COMM:iTunNORM:eng, PRIV:AverageLevel),
    a Vorbis comment in lower case."""
    if not audio.tags:
        return []
    if isinstance(audio.tags, ID3):
        return sorted({_frame_name(frame) for frame in audio.tags.values()})
    return sorted(set(audio.tags.keys()))


def _frame_name(frame):
    # mutagen's frame keys also hold values: PRIV's data, POPM's email, a URL frame's address
    parts = (getattr(frame, a) for a in ("owner", "desc", "lang") if hasattr(frame, a))
    return ":".join([frame.FrameID, *parts])


FOREIGN_PREFIXES = ("musicbrainz", "acoustid", "musicip")
FOREIGN_NAMES = {"itunes_cddb_1", "itunes_cddb_ids", "itunes_cddb_tracknumber", "itunnorm", "encoding params",
                 "itunesadvisory", "itunescatalogid", "itunesmediatype",
                 "artistsort", "albumartistsort", "albumsort", "titlesort", "composersort"}
FOREIGN_ATOMS = {"apID", "ownr", "purd", "xid ", "cnID", "atID", "plID", "geID", "sfID", "cmID", "akID",
                 "soar", "soaa", "soal", "sonm", "soco"}
SORT_FRAMES = {"TSOP", "TSO2", "TSOA", "TSOT", "TSOC"}
_INTEGER_ATOMS = {"cnID", "atID", "plID", "geID", "sfID", "cmID", "akID"}
MUSICBRAINZ_UFID = "UFID:http://musicbrainz.org"
_NOT_TEXT = re.compile(r"(.+)@(\d+)")


def bare_name(name):
    """The name a tag_names() name stands for: an MP4 freeform's after its mean, an ID3 TXXX's or COMM's
    description, any other as it is."""
    if name.startswith("----:"):
        return name.split(":", 2)[-1]
    if name.startswith("TXXX:"):
        return name[5:]
    if name.startswith("COMM:"):
        return name[5:].rpartition(":")[0]
    return name


def is_foreign(name):
    """Whether the tag of that tag_names() name is one other tools leave and the library does without:
    MusicBrainz's, AcoustID's and MusicIP's ids, iTunes' CD lookup, Sound Check, encoding and purchase,
    and the sort names, which Lyrion pairs with a credit's names by position."""
    bare = bare_name(name).lower()
    return (bare.startswith(FOREIGN_PREFIXES) or bare in FOREIGN_NAMES or name in FOREIGN_ATOMS
            or name in SORT_FRAMES or name == MUSICBRAINZ_UFID)


def _foreign_keys(tags):
    if tags is None:
        return []
    if isinstance(tags, ID3):
        return sorted(f.HashKey for f in tags.values()
                      if (isinstance(f, (TXXX, COMM, UFID)) or f.FrameID in SORT_FRAMES)
                      and is_foreign(f.HashKey))
    return sorted(k for k in tags.keys() if is_foreign(k))


def _foreign_lines(tags, key):
    if isinstance(tags, MP4Tags):
        return [_mp4_line(key, v) for v in tags[key]]
    if isinstance(tags, ID3):
        frame = tags[key]
        values = [frame.data.decode("latin-1")] if isinstance(frame, UFID) else [str(v) for v in frame.text]
    else:
        values = list(tags[key])
    return [f"{key}={v}" for v in values]


def _mp4_line(key, value):
    if not isinstance(value, MP4FreeForm):
        return f"{key}={value}"
    if value.dataformat == AtomDataType.UTF8:
        try:
            return f"{key}={bytes(value).decode('utf-8')}"
        except UnicodeDecodeError:
            pass
    return f"{key}@{int(value.dataformat)}={bytes(value).hex()}"


def foreign_tags(path):
    """["key=value"] of the tags of `path` that is_foreign() names, by key: an MP4 atom, an ID3 TXXX, COMM,
    UFID or sort frame (TXXX:<desc>, COMM:<desc>:<lang>, UFID:<owner>, TSOP), a Vorbis comment. An MP4
    freeform value that is not UTF-8 text reads "key@<data type>=<hex>". Raises ForeignTagError."""
    audio = mutagen.File(path)
    if audio is None:
        raise ForeignTagError("unsupported format for the foreign tags")
    return [line for key in _foreign_keys(audio.tags) for line in _foreign_lines(audio.tags, key)]


def replace_foreign(path, pairs):
    """Remove every tag foreign_tags() reads from `path`, then write `pairs` [(key, value)] back, as
    foreign_tags() gave them. Raises ForeignTagError."""
    try:
        audio = mutagen.File(path)
        if audio is None:
            raise ForeignTagError("unsupported format for the foreign tags")
        if audio.tags is None:
            audio.add_tags()
        for key in _foreign_keys(audio.tags):
            del audio.tags[key]
        for key, values in _foreign_written(audio.tags, pairs).items():
            if isinstance(audio.tags, ID3):
                audio.tags.add(_foreign_frame(key, values))
            else:
                audio.tags[key] = values
        audio.save()
    except ForeignTagError:
        raise
    except Exception as exc:
        raise ForeignTagError(f"write failed: {exc}") from exc


def _foreign_written(tags, pairs):
    """{key: values as `tags` take them} of `pairs` as foreign_tags() gave them."""
    out = {}
    for name, value in pairs:
        raw = _NOT_TEXT.fullmatch(name) if isinstance(tags, MP4Tags) else None
        key = raw[1] if raw else name
        if not is_foreign(key):
            raise ForeignTagError(f"not a foreign tag: {name!r}")
        if not isinstance(tags, MP4Tags):
            v = value
        elif raw:
            v = MP4FreeForm(bytes.fromhex(value), dataformat=int(raw[2]))
        else:
            v = (MP4FreeForm(value.encode("utf-8")) if key.startswith("----:")
                 else int(value) if key in _INTEGER_ATOMS else value)
        out.setdefault(key, []).append(v)
    return out


def _foreign_frame(key, values):
    kind, _, rest = key.partition(":")
    if kind == "TXXX":
        return TXXX(encoding=3, desc=rest, text=values)
    if kind == "COMM":
        desc, _, lang = rest.rpartition(":")
        return COMM(encoding=3, desc=desc, lang=lang, text=values)
    if kind == "UFID":
        return UFID(owner=rest, data=values[0].encode("latin-1"))
    if kind in SORT_FRAMES:
        return Frames[kind](encoding=3, text=values)
    raise ForeignTagError(f"not a foreign tag: {key!r}")


def read(path):
    """(read_snapshot(path), tag_names) in one read of the file; (None, None) if it is unreadable."""
    try:
        audio = mutagen.File(path)
        easy = mutagen.File(path, easy=True)
    except Exception:
        return None, None
    if audio is None or easy is None:
        return None, None
    cover = _cover(audio)
    found = {k: [str(v) for v in easy[k]] for k in (easy.keys() if easy.tags else ())
             if k.lower() not in _BULKY}
    if isinstance(audio, MP3):   # easy tags take TIT1 as the grouping, which Lyrion reads as the work
        found.pop("grouping", None)
        if audio.tags and audio.tags.get("GRP1"):
            found["grouping"] = [str(v) for v in audio.tags["GRP1"].text]
    for name, values in _raw_tags(path, audio).items():
        found[name] = found.get(name, []) + [v for v in values if v not in found.get(name, [])]
    return {
        "tags": found,
        "duration": getattr(getattr(audio, "info", None), "length", None),
        "lyrics": bool(_read_lyrics(audio)),
        "replaygain": _has_replaygain(audio),
        "cover": cover_hash(cover) if cover else None,
        "artwork": artwork.measure(cover) if cover else None,
        "leading_mdat": isinstance(audio, MP4) and leading_mdat(path),
    }, tag_names(audio)


def cover_hash(data):
    return hashlib.sha1(data).hexdigest()
