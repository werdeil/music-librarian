"""Try Lyrion's TRACKARTIST role on one M4A track: write it, then put the track back as it was.

  docker exec -i CONTAINER python - TRACK.m4a "Main Artist" "Guest" < scripts/trackartist_test.py
  docker exec -i CONTAINER python - --revert < scripts/trackartist_test.py

Writes ARTIST and a freeform ----:com.apple.iTunes:TRACKARTIST atom; the previous values are kept
in /state/trackartist-test.json for --revert. Outside the journal: undo does not know this edit.
"""
import json
import sys
from pathlib import Path

from mutagen.mp4 import MP4, MP4FreeForm

BACKUP = Path("/state/trackartist-test.json")
ARTIST = "\xa9ART"
TRACKARTIST = "----:com.apple.iTunes:TRACKARTIST"


def show(path):
    tags = MP4(path).tags or {}
    print(f"  artist      : {tags.get(ARTIST)}")
    print(f"  trackartist : {[bytes(v).decode() for v in tags.get(TRACKARTIST, [])] or None}")


def write(path, artist, guests):
    audio = MP4(path)
    if BACKUP.exists():
        sys.exit(f"{BACKUP} exists: run --revert first")
    BACKUP.write_text(json.dumps({
        "path": str(path), "artist": audio.tags.get(ARTIST),
        "trackartist": [bytes(v).decode() for v in audio.tags.get(TRACKARTIST, [])]}))
    print("before:")
    show(path)
    audio.tags[ARTIST] = [artist]
    audio.tags[TRACKARTIST] = [MP4FreeForm(g.strip().encode()) for g in guests.split(";") if g.strip()]
    audio.save()
    print("after:")
    show(path)


def revert():
    saved = json.loads(BACKUP.read_text())
    path = saved["path"]
    audio = MP4(path)
    if saved["artist"] is None:
        audio.tags.pop(ARTIST, None)
    else:
        audio.tags[ARTIST] = saved["artist"]
    if saved["trackartist"]:
        audio.tags[TRACKARTIST] = [MP4FreeForm(v.encode()) for v in saved["trackartist"]]
    else:
        audio.tags.pop(TRACKARTIST, None)
    audio.save()
    BACKUP.unlink()
    print(f"reverted {path}:")
    show(path)


def main():
    args = sys.argv[1:]
    if args == ["--revert"]:
        revert()
    elif len(args) == 3 and args[0].lower().endswith(".m4a"):
        write(Path(args[0]), args[1], args[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
