"""An album's tracks downloaded to the browser, as they are or as MP3: prepared in the background, one
download at a time, in the state folder, where they wait for KEEP_SECONDS. The library is only read."""
import secrets
import shutil
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path

from flask import jsonify, redirect, render_template, request, send_file, url_for

from music_librarian.core.files import AUDIO_EXT, is_junk
from music_librarian.media import export
from music_librarian.web import library
from music_librarian.web.common import place, refused

FOLDER = "downloads"
KEEP_SECONDS = 3600
FORMATS = ("mp3", "original")


@dataclass
class Download:
    """A download asked for: `file` once ready, `error` once failed."""
    folder: Path      # the album's
    rel: str          # the same, relative to the library
    names: list
    mp3: bool
    work: Path        # its own folder, in the state folder
    done: int = 0
    file: Path | None = None
    error: str | None = None

    @property
    def percent(self):
        return round(100 * self.done / len(self.names))

    def prepare(self, stopped):
        """Fill `work` with the one track asked for, or a zip of them and the folder.jpg."""
        self.work.mkdir(parents=True)
        cover = library.cover_file(self.folder)
        embedded = cover.read_bytes() if cover else None
        if len(self.names) == 1:
            self.file = self.track(self.names[0], embedded, set())
            return
        whole = self.work / f"{self.folder.name}.zip"
        taken = set()
        with zipfile.ZipFile(whole, "w") as out:   # stored: audio does not compress
            for name in self.names:
                if stopped.is_set():
                    return
                track = self.track(name, embedded, taken)
                out.write(track, f"{self.folder.name}/{track.name}")
                track.unlink()
                self.done += 1
            if cover:
                out.write(cover, f"{self.folder.name}/{cover.name}")
        self.file = whole

    def track(self, name, cover, taken):
        """The track written to `work`, under a name not in `taken`, then added to it."""
        source = self.folder / name
        converted = self.mp3 and export.is_lossless(source)
        stem, suffix = source.stem, ".mp3" if converted else source.suffix
        target, n = f"{stem}{suffix}", 2
        while target.lower() in taken:
            target, n = f"{stem} ({n}){suffix}", n + 1
        taken.add(target.lower())
        if converted:
            export.to_mp3(source, self.work / target, cover)
        else:
            shutil.copyfile(source, self.work / target)
        return self.work / target


class Downloads:
    """The downloads asked for since the dashboard started, by id."""

    def __init__(self, state_dir, stopped):
        self.root, self.stopped = state_dir / FOLDER, stopped
        self.held, self.one_at_a_time = {}, threading.Lock()
        shutil.rmtree(self.root, ignore_errors=True)

    def get(self, key):
        return self.held.get(key)

    def start(self, folder, rel, names, mp3):
        key = secrets.token_hex(8)
        self.held[key] = Download(folder, rel, names, mp3, self.root / key)
        threading.Thread(target=self.run, args=(key,), name="web-download", daemon=True).start()
        return key

    def run(self, key):
        download = self.held[key]
        try:
            with self.one_at_a_time:
                if not self.stopped.is_set():
                    download.prepare(self.stopped)
        except Exception as e:
            download.error = str(e) or type(e).__name__
            shutil.rmtree(download.work, ignore_errors=True)
        self.stopped.wait(KEEP_SECONDS)
        del self.held[key]
        shutil.rmtree(download.work, ignore_errors=True)


def register(app, ctx, stopped):
    """Add the pages that download an album's tracks to the app."""
    downloads = Downloads(ctx.state_dir, stopped)

    def choice(rel, folder, **shown):
        tracks = library.tracks_of(folder)
        return render_template("download.html", folder=rel, tracks=tracks, common=library.common(tracks),
                               **shown)

    @app.get("/library/album/download")
    def download_page():
        rel = request.args.get("folder", "")
        folder = library.album_folder(ctx.root, rel)
        return refused("album_gone", 404) if folder is None else choice(rel, folder)

    @app.post("/library/album/download")
    def download_tracks():
        rel, kind = request.form.get("folder", ""), request.form.get("format")
        folder = library.album_folder(ctx.root, rel)
        if folder is None:
            return refused("album_gone", 404)
        asked = set(request.form.getlist("track"))
        found = [p for p in sorted(folder.iterdir()) if p.name in asked and p.is_file()
                 and p.suffix.lower() in AUDIO_EXT and not is_junk(p)]
        if not found or kind not in FORMATS:
            return choice(rel, folder, none_picked=True), 400
        free = shutil.disk_usage(ctx.state_dir).free
        if sum(p.stat().st_size for p in found) > free:
            return refused("upload_no_room", 507, free=free // 1024 ** 2)
        key = downloads.start(folder, rel, [p.name for p in found], kind == "mp3")
        return redirect(url_for("download_ready", key=key, **place()))

    @app.get("/library/download/<key>")
    def download_ready(key):
        download = downloads.get(key)
        if download is None:
            return refused("download_gone", 404)
        size = download.file.stat().st_size if download.file else 0
        return render_template("download_ready.html", key=key, download=download,
                               size=max(round(size / 1024 ** 2), 1))

    @app.get("/library/download/<key>/state")
    def download_state(key):
        """What app.js polls: ready too once failed or gone, for the page to reload and tell it."""
        download = downloads.get(key)
        return jsonify(ready=download is None or bool(download.file or download.error),
                       percent=download.percent if download else 100)

    @app.get("/library/download/<key>/file")
    def download_sent(key):
        download = downloads.get(key)
        if download is None or download.file is None:
            return refused("download_gone", 404)
        return send_file(download.file, as_attachment=True, download_name=download.file.name)
