"""Output of the commands: stdout, plus journald with --syslog."""
import sys
import unicodedata


class Log:
    """stdout, plus journald (tag music-librarian) with --syslog, plus `tee` when set
    (the run history, see runs.py)."""

    def __init__(self, use_syslog=False, ident="music-librarian"):
        self.syslog = None
        self.ident = ident
        self.tee = None
        # a non-UTF-8 file name (e.g. \x92) must not crash the output
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="backslashreplace")
        if use_syslog:
            import syslog  # pylint: disable=import-outside-toplevel  # only with --syslog
            self.syslog = syslog

    def __call__(self, msg=""):
        # invisible control characters (e.g. U+0092) shown escaped
        msg = "".join(f"\\x{ord(c):02x}" if unicodedata.category(c) == "Cc" and c != "\n"
                      else c for c in msg)
        print(msg, flush=True)
        if self.tee:
            self.tee(msg)
        if self.syslog and msg.strip():
            line = " ".join(part.strip() for part in msg.splitlines() if part.strip())
            # reopened on every line: import and organize each have their own tag
            self.syslog.openlog(self.ident)
            # a non-UTF-8 file name (e.g. \x92) must not crash the log
            self.syslog.syslog(line.encode("utf-8", "backslashreplace").decode())

    def child(self, ident):
        """A Log under another syslog tag, writing to the same tee."""
        out = Log(self.syslog is not None, ident)
        out.tee = self.tee
        return out


class Buffer:
    """Keeps the lines instead of printing them, for output shown only on failure."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg=""):
        self.lines.append(msg)

    def text(self):
        return "\n".join(self.lines)


def count(n, noun, plural=None):
    """"1 track", "2 tracks"."""
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def rough(seconds):
    """A duration as read at a glance: `under a minute`, `~12 min`, `~2 h 10 min`."""
    minutes = round(seconds / 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"~{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"~{hours} h {minutes} min" if minutes else f"~{hours} h"
