"""Read an image's dimensions from its header bytes (only the first bytes of a file are ever
needed), measure a cover, convert an image to JPEG with ffmpeg and scale one down with Pillow.
"""
import io
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from music_librarian.media import tool

COVER = "folder.jpg"
KEPT = "covers"   # where a replaced folder.jpg goes, in the state folder

_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(buf):
    pos, end = 2, len(buf)
    while pos + 9 <= end:
        if buf[pos] != 0xFF:
            pos += 1
            continue
        marker = buf[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            pos += 2
            continue
        if marker in (0xDA, 0xD9):
            return None
        if marker in _JPEG_SOF:
            return ("jpeg", int.from_bytes(buf[pos + 7:pos + 9], "big"),
                    int.from_bytes(buf[pos + 5:pos + 7], "big"))
        pos += 2 + int.from_bytes(buf[pos + 2:pos + 4], "big")
    return None


def _webp_size(buf):
    if len(buf) < 30:
        return None
    chunk = buf[12:16]
    if chunk == b"VP8X":
        return ("webp", int.from_bytes(buf[24:27], "little") + 1,
                int.from_bytes(buf[27:30], "little") + 1)
    if chunk == b"VP8 ":
        return ("webp", int.from_bytes(buf[26:28], "little") & 0x3FFF,
                int.from_bytes(buf[28:30], "little") & 0x3FFF)
    if chunk == b"VP8L":
        bits = int.from_bytes(buf[21:25], "little")
        return "webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def _png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        return None
    return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _gif_size(data):
    if data[:3] != b"GIF" or len(data) < 10:
        return None
    return "gif", int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")


def _bmp_size(data):
    if data[:2] != b"BM" or len(data) < 26:
        return None
    # A bottom-up bitmap states its height as a negative number.
    width = int.from_bytes(data[18:22], "little", signed=True)
    height = int.from_bytes(data[22:26], "little", signed=True)
    return "bmp", abs(width), abs(height)


def _riff_size(data):
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    return _webp_size(data)


def _soi_size(data):
    if data[:2] != b"\xff\xd8":
        return None
    return _jpeg_size(data)


_READERS = (_png_size, _gif_size, _bmp_size, _riff_size, _soi_size)


def image_size(data):
    """Return (format, width, height) for JPEG/PNG/GIF/BMP/WebP bytes, else None.

    `format` is a lowercase name ("jpeg", "png", ...). None means the bytes seen
    so far don't pin the size down — either they aren't a known image, or the
    header hasn't arrived yet, so a caller streaming a file can keep reading and
    ask again. A JPEG carrying a large colour profile can push its SOF marker
    hundreds of kilobytes into the file.
    """
    for reader in _READERS:
        size = reader(data)
        if size:
            return size
    return None


def small_below(environ=os.environ):
    """The size in px, on the smaller side, under which a cover counts as small: $SMALL_COVER_BELOW,
    500 by default."""
    try:
        return max(1, int(environ.get("SMALL_COVER_BELOW", "")))
    except ValueError:
        return 500


SMALL = small_below()   # read once: the album list and its filters are built with it
SIDE_EDGES = (300, 500, 800, 1000, 1500)   # px: <300, 300-499, 500-799, 800-999, 1000-1499, >=1500
HEAD_BYTES = 64 * 1024


def measure(data):
    """{"format", "width", "height", "bytes"} of image bytes, the first three None when unknown."""
    size = image_size(data) or (None, None, None)
    return {"format": size[0], "width": size[1], "height": size[2], "bytes": len(data)}


def measure_file(path):
    """measure() of an image file, read only as far as its header; None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            total = os.fstat(handle.fileno()).st_size
            data = handle.read(HEAD_BYTES)
            while image_size(data) is None and len(data) < total:
                more = handle.read(len(data))
                if not more:
                    break
                data += more
    except OSError:
        return None
    return {**measure(data), "bytes": total}


def side(measured):
    """The smaller side in px of a measure(), the one that decides how sharp it shows; None when
    unknown or there is none."""
    if not measured or not measured.get("width") or not measured.get("height"):
        return None
    return min(measured["width"], measured["height"])


class NotAnImage(Exception):
    """Bytes ffmpeg cannot read as an image."""


def as_jpeg(data):
    """(JPEG bytes, image_size() of them) of an image in any format ffmpeg reads, the bytes as they
    are for a JPEG. Raises NotAnImage."""
    dims = image_size(data)
    if dims and dims[0] == "jpeg":
        return data, dims
    with tempfile.TemporaryDirectory() as work:
        source, target = Path(work) / "image", Path(work) / "cover.jpg"
        source.write_bytes(data)
        done = tool.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(source), "-frames:v", "1",
                         "-pix_fmt", "yuvj420p", "-q:v", "2", str(target)], tool.PROBE_SECONDS)
        converted = target.read_bytes() if done.returncode == 0 and target.exists() else b""
    dims = image_size(converted)
    if not dims:
        raise NotAnImage(done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "not an image")
    return converted, dims


def thumbnail(data, box):
    """(bytes, mime type) of the image `data` scaled down to fit a `box` px square, as a JPEG; None
    for one already that small or bytes Pillow cannot read."""
    dims = image_size(data)
    if dims and max(dims[1], dims[2]) <= box:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("RGB", (box, box))
            shown = ImageOps.exif_transpose(image).convert("RGB")
            shown.thumbnail((box, box), Image.Resampling.BICUBIC)
            out = io.BytesIO()
            shown.save(out, "JPEG", quality=82)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return out.getvalue(), "image/jpeg"
