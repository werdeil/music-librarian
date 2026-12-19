"""Batch-embed lyrics into the tags of every music file in a folder.

Walks a directory, reads each track's metadata, fetches plain-text lyrics from
the configured web providers (lyrics/) and writes them into the file's
lyrics tag (media/tags.py). Lyrion is never involved: run it whenever, then let
Lyrion pick the changes up on its next scan.

Usage:
    python -m music_librarian.enrich.lyrics /path/to/music [--dry-run [--look-up]] [--force]
                                            [--clear] [--no-verify] [--delay 0.5]
                                            [--verbose]

A dry run counts the files it would look up without looking them up, with the time that
would take; with --look-up it looks them up too and reports what would be written.

Because tags are written permanently (and then propagate to Lyrion, other
players and backups), a result is only accepted when the provider's own
metadata matches the file's title/artist/duration — a mismatch is worse than no
lyrics, and a miss can always be retried later. Pass --no-verify to turn that
check off and take whatever a provider returns.

--clear drops the existing lyrics tag when nothing is found online, so the file
matches what providers actually carry. Like --force it processes already-tagged
files too (it must look them up to know whether to clear), so a --clear run
hits the web for every file; combine with --force to also overwrite when found.
A result that fails verification counts as "nothing usable found", so --clear
treats it like a miss and still drops the tag — verification decides what gets
written, not what gets cleared. A file whose lookup reached no provider at all
is left untouched instead: that says nothing about what the providers carry.

Several targets are accepted, and shell-style wildcards work even when quoted
(or when the shell finds no match and passes the pattern through literally):
    python -m music_librarian.enrich.lyrics /path/to/music/A*
    python -m music_librarian.enrich.lyrics "/path/to/music/A*" /path/to/music/B*
Each target may be a directory (scanned recursively) or a single music file.

Every file without lyrics is looked up on every pass, those awaited (lyrics/awaited.py) too; a
track written lyrics, or the instrumental mark, is no longer awaited.

A provider that calls a track instrumental gets "[Instrumental]" written as its lyrics, which
keeps it from being looked up again. --force and --clear treat the mark as any lyrics, and
existing lyrics only give way to it under --clear.

A stop request lets the current file finish, then stops (exit code 4); a tag that
could not be written gives exit code 2. A miss, a rejected match or an unreachable
provider is not a failure: the next pass looks the file up again.

Config comes from the environment. Provider order comes from LYRICS_PROVIDERS
(defaults to lrclib,netease; add musixmatch to use it); LRCLIB_TIMEOUT (seconds, default 15)
is honored too — raise it for big batches when LRCLIB is slow under load.
"""

import argparse
import os
import sys
import time

from music_librarian.core.lock import STOP, handle_stop_signals
from music_librarian.core.log import Log
from music_librarian.core.state import state_path
from music_librarian.enrich.common import ESTIMATE, album_folders, estimate, finish, label
from music_librarian.lyrics import INSTRUMENTAL, enabled_providers, fetch_lyrics, is_instrumental
from music_librarian.lyrics.matching import int_duration
from music_librarian.lyrics import awaited
from music_librarian.media import metadata_cache, tags
from music_librarian.media.metadata_cache import MetadataCache

# seconds a lookup waits on the providers, the --delay after it aside
LOOKUP_SECONDS = 1.0


def music_files(targets, log):
    """(path, name shown in the log) for every music file under `targets`, in order."""
    for folder, files in album_folders(targets, log):
        for path in files:
            yield path, os.path.join(label(folder), os.path.basename(path))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Embed web lyrics into the tags of music files in a folder."
    )
    parser.add_argument(
        "targets", nargs="+",
        help="Directories or files to process. Shell-style wildcards (e.g. "
             "A*) are accepted, even quoted.",
    )
    parser.add_argument(
        "--delay", type=float, default=0.5,
        help="Seconds to wait between web lookups, to stay polite (default 0.5).",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Overwrite the lyrics tag even when one is already present.",
    )
    parser.add_argument(
        "--clear", action="store_true",
        help="Remove an existing lyrics tag when nothing is found online "
             "(processes already-tagged files too, so it queries the web for "
             "every file).",
    )
    parser.add_argument(
        "--no-verify", action="store_true",
        help="Accept a provider's lyrics even when its own title/artist/duration "
             "don't match the file. Off by default: since tags are written "
             "permanently, a mismatched result is worse than no lyrics.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Report what would happen without writing any tag.",
    )
    parser.add_argument(
        "--look-up", action="store_true",
        help="With --dry-run, look the lyrics up online too, to report what would be written "
             "(a dry run otherwise only counts the files it would look up).",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Log every file, including those skipped.",
    )
    return parser.parse_args(argv)


def lookup(meta, args):
    """The plain lyrics found online for a track and the provider's answer."""
    plain, result = found(meta, verify=not args.no_verify)
    time.sleep(args.delay)
    return plain, result


def found(meta, verify=True):
    """The plain lyrics the providers have for a track ({artist, title, album, duration}), synced
    ones made plain, and the provider's answer."""
    result = fetch_lyrics(artist=meta["artist"], title=meta["title"], album=meta.get("album"),
                          duration=meta.get("duration"), verify=verify)
    plain = result.get("lyrics")
    if not plain and result.get("synced"):
        plain = tags.lrc_to_plain(result["synced"])
    return plain, result


def look_up_track(path, typed=None):
    """What the providers have for the file at `path`, for its album's page, looked up with the
    artist, title and album of `typed` where they are not blank, else the file's: (its plain lyrics,
    the INSTRUMENTAL mark, or None; where the answer came from, or why there is none: "no
    metadata", "none", "rejected", "unavailable"; the candidates turned down, as fetch_lyrics lists
    them, each with the file's own whole seconds as "expected" and what it would put in the tag as
    "text"). Writes nothing."""
    meta = metadata_cache.metadata(tags.read_snapshot(path))
    if meta:
        meta.update({key: value for key, value in (typed or {}).items() if value})
    if not meta or not meta.get("artist") or not meta.get("title"):
        return None, "no metadata", []
    plain, result = found(meta)
    source = result.get("source")
    if plain:
        return plain, source, []
    if result.get("instrumental"):
        return INSTRUMENTAL, source, []
    expected = int_duration(meta.get("duration"))
    return None, source, [{**r, "expected": expected, "text": tag_text(r)}
                          for r in result.get("rejected", [])]


def tag_text(candidate):
    """What a provider's answer puts in a lyrics tag: the INSTRUMENTAL mark, plain lyrics (synced ones
    made plain), or None."""
    if candidate.get("instrumental"):
        return INSTRUMENTAL
    if candidate.get("lyrics"):
        return candidate["lyrics"]
    return tags.lrc_to_plain(candidate["synced"]) if candidate.get("synced") else None


def write(path, rel, plain, args, log, note=""):
    """Write `plain` (or clear the tag when it is None); the outcome counted."""
    verb, done = ("clear", "CLEARED ") if plain is None else ("write", "LYRICS  ")
    if args.dry_run:
        log(f"WOULD    {verb} {rel}{note}")
        return "cleared" if plain is None else "written"
    try:
        if plain is None:
            tags.clear_lyrics(path)
        else:
            tags.write_lyrics(path, plain)
    except tags.LyricsTagError as exc:
        log(f"FAILED   {rel}: {exc}")
        return "failed"
    log(f"{done} {rel}{note}")
    return "cleared" if plain is None else "written"


MISSES = {"unavailable": ("unreachable", "OFFLINE  {}  (lyrics services unreachable)"),
          "rejected": ("rejected", "REJECTED {}  (no confident match)")}


def handle(path, rel, args, log, cache, answered):
    """Look one file up and write what was found; the outcome counted, the metadata of a track
    given lyrics or the instrumental mark appended to `answered`."""
    snap = cache.snapshot(path)
    meta = metadata_cache.metadata(snap)
    if not meta or not meta.get("artist") or not meta.get("title"):
        if args.verbose:
            log(f"SKIPPED  (no artist or title)  {rel}")
        return "no metadata"
    already = snap["lyrics"]
    # --force overwrites and --clear may drop the tag: both have to look the file up
    if already and not args.force and not args.clear:
        if args.verbose:
            log(f"SKIPPED  (has lyrics)  {rel}")
        return "already"
    if args.dry_run and not args.look_up:
        return "to look up"

    plain, result = lookup(meta, args)
    source = result.get("source")
    if plain:
        if already and not args.force:
            if args.verbose:
                log(f"SKIPPED  (found online, kept the existing lyrics)  {rel}")
            return "already"
        outcome = write(path, rel, plain, args, log)
    elif result.get("instrumental"):
        outcome = instrumental(path, rel, already, args, log)
    else:
        outcome = missed(path, rel, already, args, log, source)
    if outcome in ("written", "cleared", "instrumental") and not args.dry_run:
        cache.snapshot(path)
        if outcome != "cleared":
            answered.append(meta)
    return outcome


def missed(path, rel, already, args, log, source):
    """Clear the tag of a track found nowhere under --clear, else log the miss; the outcome counted."""
    # an unreachable provider says nothing about what the providers carry: never cleared
    if already and args.clear and source != "unavailable":
        return write(path, rel, None, args, log)
    key, line = MISSES.get(source, ("not found", "NONE     {}"))
    log(line.format(rel))
    return key


def instrumental(path, rel, already, args, log):
    """Write the INSTRUMENTAL mark a provider's answer calls for, unless the track carries it
    already; the outcome counted."""
    if already and is_instrumental(tags.read_lyrics(path)):
        return "instrumental"
    if already and not args.clear:
        if args.verbose:
            log(f"SKIPPED  (instrumental online, kept the existing lyrics)  {rel}")
        return "already"
    outcome = write(path, rel, INSTRUMENTAL, args, log, "  (instrumental)")
    return "instrumental" if outcome == "written" else outcome


def main(argv=None):
    args = parse_args(argv)
    log = Log()
    if not enabled_providers():
        providers = os.getenv("LYRICS_PROVIDERS", "")
        log(f"SKIPPED  lyrics: LYRICS_PROVIDERS={providers!r} names no known provider")
        return 0
    counts = dict.fromkeys(("scanned", "to look up", "written", "cleared", "already", "not found", "rejected",
                            "unreachable", "instrumental", "no metadata", "failed"), 0)
    stopped, answered = False, []
    with MetadataCache(state_path()) as cache:
        for path, rel in music_files(args.targets, log):
            if STOP.is_set():
                log("STOP     requested: the next files are left for the next pass")
                stopped = True
                break
            counts["scanned"] += 1
            counts[handle(path, rel, args, log, cache, answered)] += 1
    awaited.unmark(state_path(), answered)

    if counts["to look up"]:
        counts[ESTIMATE] = estimate(counts["to look up"] * (LOOKUP_SECONDS + args.delay))
    return finish("Lyrics", counts, stopped, log)


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
