# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A command-line tool, shipped as a single Docker container, that keeps a music library filed the way Apple Music does, imports new music from a drop folder (the Inbox), fills in missing ReplayGain, covers and lyrics, splits the composer and artist credits that hold several names, and unifies one artist spelled several ways. `watch --listen` also serves a dashboard (Flask) of the recent runs and the library's albums, which queues passes (tag edits included) for `watch` to run. Commands: `organize`, `import`, `enrich`, `split`, `dedupe`, `tag` (tag fields rewritten, then refiled), `cover` (an album's folder.jpg replaced, then embedded), `delete` (tracks moved to the state folder's trash, with the folders left empty), `playcounts` (Lyrion's orphan play counts given back to tracks), `physical` (the albums of the Discogs collection marked PHYSICAL in their comment), `scan` (the metadata cache), `deezer` (albums and playlists downloaded from Deezer into the Inbox), `watch` (the container's long-running process) and `undo`. It can carry play counts and ratings over into a Lyrion Music Server database when files move. See the README for what each command does and `docs/` for the details.

## Commands

The package targets **Python 3.12** and installs as `music_librarian` from `src/`. The tests need ffmpeg.

```bash
pip install -r requirements-dev.txt -e .

python -m pytest -q -n auto  # tests, in parallel (CI: tests job, with --cov: coverage of 94 % at least)
pylint src tests             # lint, must stay at 10/10 (CI: lint job)
npx --yes eslint@9 src/music_librarian/web/static/*.js   # the dashboard's scripts (CI: lint job)
docker build --target test . # the tests again, inside the container (CI: image job)
docker compose build         # the image, which checks its tools as it builds (CI: image job)

music-librarian organize --root /path/to/library     # dry run
music-librarian import --inbox /path/to/inbox --root /path/to/library
```

Pylint is configured in `pyproject.toml`: docstring-required checks and `broad-exception-caught` are disabled, lines go up to 110 characters. Match those norms rather than fighting them.

**Judge pylint by its exit code, never by its score.** It still prints "rated at 10.00/10" above a message such as `line-too-long`, and CI fails on any message. Before every push, run `pylint src tests; echo "exit $?"` and read the whole output: anything but `exit 0` is a failure to fix.

## Architecture

[docs/architecture.md](docs/architecture.md) maps the package: `core/` (log, journal, lock and stop handling, state), `organize/`, `importer.py`, `enrich/`, `split/`, `dedupe/`, `lyrics/` (one module per provider), `media/`, `integrations/lyrion.py`, `playcounts/`, `deezer/` (the Deezer download into the Inbox), `physical/` (the Discogs collection's albums marked), `web/` (the dashboard), `scan.py`, `tag.py`, `cover.py`, `delete.py`, `repeats.py`, `watch.py` and `cli.py`. The naming rules are in [docs/naming-rules.md](docs/naming-rules.md), the credit split in [docs/splitting.md](docs/splitting.md), the artist aliases in [docs/dedupe.md](docs/dedupe.md), the Lyrion carry-over and the orphan play counts in [docs/lyrion.md](docs/lyrion.md), the dashboard in [docs/web.md](docs/web.md), the Deezer download in [docs/deezer.md](docs/deezer.md), the physical albums in [docs/physical.md](docs/physical.md).

Imports inside the package are absolute (`from music_librarian.core.lock import STOP`). The tests mirror the package under `tests/` and run with `--import-mode=importlib`.

## Behaviour that must not regress

- **Dry run by default.** Without `--apply`, no command run by hand changes anything in the library or the Inbox (`watch` applies the passes it runs, the dashboard's only once their dry run is applied); only the metadata cache, the run history and the genre list a scan writes when there is none, in the state folder, are written, the dashboard's own files of answers (decisions, aliases, genres, awaited lyrics, the guests kept in the title, the physical review's answers, the cover review's answers and the candidates it downloaded, the tracks prepared for a download), and the Discogs collection a `physical` dry run read. Every move goes through the journal (`core/journal.py`), so a pass can always be undone with `undo`; a `delete` pass only for 30 days, until `watch` empties its trash.
- **A deletion is confirmed twice.** `delete --apply` asks for the number of tracks to be typed back unless `--yes`; the dashboard shows what goes, then takes a box and a button, both checked by the server. Nothing is deleted from the library other than by a move to the trash, junk files aside.
- **A dry run of `enrich` never reaches the network nor ffmpeg.** What is decided locally is shown change by change; what needs a lookup or a measure is counted, with the time it would take, so that a dry run never makes the requests its applied pass would make again. A lookup asked by hand from the dashboard may reach the network outside a pass (an album's editions, a track's lyrics, a sharper cover, the Deezer arl checked): it writes nothing to the library, and what it keeps goes to the state folder.
- **A dry run of `deezer` reads Deezer's metadata only, and one of `physical` the Discogs collection only.** They are the two dry runs that reach the network outside the dashboard's lookups: `deezer` reads the album, playlist and tracks (and where a `link.deezer.com` short link leads), never calls `get_url` and downloads nothing; `physical` reads the collection and writes nothing but its copy in the state folder; no pass ever writes to Discogs. The dashboard never asks Discogs for the collection: it reads that copy.
- **Messages are in English**, and each log line starts with an 8-character tag (`MOVE`, `CONFLICT`, `SKIPPED`, `ERROR`, `STOP`, `LOCKED`…) so the output lines up; summaries read `key: value`, under a `--- <Command> summary ---` title, and leave zero counts out. A path under the library root is shown relative to it (`core.files.relative`), and a count goes through `core.log.count` (`1 track`, `2 tracks`), never `track(s)`.
- **Tests never touch a real library.** They build their audio files with ffmpeg in a temporary folder (`tests/conftest.py`), and never reach a real Lyrion database or a lyrics provider: the conftest fails any test that reaches a host other than this one.

## Documentation

**`README.md` and `README.fr.md` are kept in lockstep**: a change to one lands in the other in the same PR. The pages under `docs/` are in English only, and every link to them from the French README is flagged "(en anglais)". The dashboard is bilingual too: every string it shows lives in `web/i18n/`, in `fr.py` and `en.py` with the same keys, never hardcoded in a template or a script; a test that shows a string missing from them fails. A link on the dashboard is a few words, the name of what it opens or a short "see", never a whole sentence or line: a count stays text next to its link, or becomes a tile or a button.

**`docs/web.md` documents what the dashboard lets one do and the rules a change must keep, not what its pages look like.** It names what is non-obvious from the screen and the code (a dry run first, an edit refused when the file changed, where an answer is kept, what reaches the network) and points to the code; colours, layout, the order of a page's parts and the wording of its buttons stay out of it, so a purely visual change leaves it alone.

## Code style & comments

**Comments are the exception, not the norm.** The default is no comment: intent belongs in naming and small functions, not in prose. When you touch a block, delete the comments in it that the rules below don't justify.

A comment (or docstring) must earn its place. The only things that justify one:

- **A constraint the code cannot show**: a locking or ordering rule, an invariant that a refactor could silently break.
- **An external quirk**: Apple Music's naming, Lyrion's URL encoding, a provider blocking default user agents. Things no amount of local reading would reveal.
- **An accepted risk**: a deliberate trade-off a reviewer would otherwise flag.
- **A public contract**: a docstring stating arguments, return shape and side effects, when they are not obvious from the name.

Rules for the comments that do survive:

- **Two lines max** for any code comment, block or inline. If the rationale needs a paragraph, it belongs in the commit message or the PR description.
- **No motivation, no problem-story in the code.** State the surviving constraint in a clause and stop, never the symptom it fixes or why the value is what it is. That is the commit message's job.
- **Timeless: describe the state, not the change.** Write "the lock is reentrant within a process", never "made the lock reentrant".
- **Never narrate the obvious**: what the next line does, section banners, restating a name.

## Commits and pull requests

**Commit subjects and PR titles follow Conventional Commits: `type(scope): summary`.** PRs are squash-merged, so the title becomes the commit subject on `main` and a line of the release notes. Types: `feat`, `fix`, `refactor`, `docs`, `chore`. The scope is the area touched (`organize`, `import`, `watch`, `enrich`, `split`, `dedupe`, `tag`, `lyrics`, `lyrion`, `deezer`, `physical`, `web`, `docker`, `ci`, `deps`), dropped when the change is repo-wide. Lowercase after the colon, imperative, no trailing period, short enough to read in `git log --oneline`. The `Pull request` workflow fails a title that breaks this form and labels the PR with its type and the areas its files touch (`.github/labeler.yml`); the release notes are grouped by those labels (`.github/release.yml`).

**PR titles, PR descriptions and commit messages are written in English.** Only the READMEs are bilingual.

**When opening a PR, follow `.github/pull_request_template.md`**: fill in the problem, the solution and how it was tested, and work through its checklist.

**Keep a PR body short.** "Problem" is the state of things without the PR, in a paragraph, never the investigation that found it. "Solution" is what the branch does about it. "How it was tested" covers only what the checklist doesn't: the verification specific to this change, and anything left unverified. Measurements, tables and alternatives considered belong in the commit message. **The three sections together stay under 200 words**: count them.

**Markdown is never hard-wrapped: one paragraph is one line, however long.** That holds for the files in this repo (CLAUDE.md, the READMEs, `docs/`, the PR template) and for PR, issue and review bodies alike. Only prose joins up: code fences, tables and list items keep their line breaks. The commit message is the exception: it stays wrapped at about 72 columns because git shows it verbatim.

**Never post progress commentary on a PR.** A comment is for something the maintainer has to act on or could not get from the branch, not "pushed a follow-up" or "fixed the regression". Pushing commits is how progress is reported; the commit messages carry the reasoning, and the description carries the current state.

**A PR describes the branch as it now stands, not how it got there.** Before calling a PR ready, every time, re-read the title and body against `git diff origin/main...HEAD` (with the `origin/`: a local `main` can lag). The title is the squash-merge commit subject, so it has to name what finally landed.

**Assign every PR to its author as soon as it is opened**: the GitHub account that opened it, read from the PR itself. When the tool that opens the PR takes no assignee, set it straight after through the issue API (a PR is an issue).

**Never merge a PR** on this repo: merging is the maintainer's call, always. Prepare and push the branch, open or update the PR, and leave the merge to a human.
