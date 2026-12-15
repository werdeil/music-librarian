"""The dashboard's HTTP server, run in a thread of watch."""
import threading

from waitress import create_server

from music_librarian.web.app import Context, create_app
from music_librarian.web.uploads import MAX_FILE


class Dashboard:
    """The dashboard served, and its threads, until close()."""

    def __init__(self, ctx: Context, listen):
        host, port = listen
        self.stopped = threading.Event()
        self.server = create_server(create_app(ctx, build_now=True, stopped=self.stopped), host=host,
                                    port=port, threads=4, max_request_body_size=MAX_FILE)
        self.url = f"http://{host}:{self.server.effective_port}"
        threading.Thread(target=self.server.run, name="web", daemon=True).start()

    def close(self):
        """Stop serving; waitress's close() leaves its worker threads running."""
        self.stopped.set()
        self.server.close()
        self.server.task_dispatcher.shutdown()


def serve(ctx: Context, listen, log):
    """Start serving the dashboard on `listen` (host, port) in daemon threads; return it, for its
    close()."""
    dashboard = Dashboard(ctx, listen)
    log(f"WEB      dashboard on {dashboard.url}")
    return dashboard
