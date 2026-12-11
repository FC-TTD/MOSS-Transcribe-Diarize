"""Move legacy bookmarks to the same project on the employee portal."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class Bookmark(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path)
        if path.path not in ('/', '/document'):
            self.send_error(410, 'Open the workbench through the employee portal')
            return
        # Browsers inherit the fragment when the redirect target omits it.
        location = 'https://ttd.honeywave.net/apps/dialogue-cue' + path.path
        if path.query:
            location += '?' + path.query
        self.send_response(302)
        self.send_header('Location', location)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', '0')
        self.end_headers()

    do_HEAD = do_GET


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', 8000), Bookmark).serve_forever()
