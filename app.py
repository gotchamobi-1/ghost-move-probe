"""The throwaway app APPCELL-1's proof moves between cells (docs/runbooks/app-move-proof.md).

It does the three things that make an app's move hard, and nothing else:

- it creates its own tables when it starts, as most real apps do, so a move
  that loads data over an app that has already started is caught;
- it keeps rows in a table with a key and in one without, so a load that
  drops rows or doubles them is caught;
- it answers on `/` only once its database answers, so a move that starts it
  where it cannot reach its database is caught.

`GET /` answers "ok" and the row counts. `POST /mark?v=NAME` writes one row
named NAME to each table and needs `X-Probe-Token` equal to the `PROBE_TOKEN`
setting; with no setting it writes nothing. `GET /marks` lists every row.
Standard library plus psycopg, and nothing to configure but `DATABASE_URL`
and `PROBE_TOKEN`.
"""

import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import psycopg

DSN = os.environ.get("DATABASE_URL", "")
TOKEN = os.environ.get("PROBE_TOKEN", "")
PORT = int(os.environ.get("PORT", "8080"))
STARTED = time.time()


def db():
    return psycopg.connect(DSN, connect_timeout=5, autocommit=True)


def boot():
    """What a real app does at start-up: make its tables if they are missing."""
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS keyed (id serial PRIMARY KEY, v text, at timestamptz DEFAULT now())")
        conn.execute("CREATE TABLE IF NOT EXISTS unkeyed (v text, at timestamptz DEFAULT now())")


def counts():
    with db() as conn:
        keyed = conn.execute("SELECT count(*) FROM keyed").fetchone()[0]
        unkeyed = conn.execute("SELECT count(*) FROM unkeyed").fetchone()[0]
    return {"keyed": keyed, "unkeyed": unkeyed, "up_s": int(time.time() - STARTED)}


class Probe(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == "/":
                return self._send(200, {"ok": True, **counts()})
            if path == "/marks":
                with db() as conn:
                    keyed = [r[0] for r in conn.execute("SELECT v FROM keyed ORDER BY id")]
                    unkeyed = [r[0] for r in conn.execute("SELECT v FROM unkeyed ORDER BY at")]
                return self._send(200, {"keyed": keyed, "unkeyed": unkeyed})
        except Exception as exc:  # the database did not answer
            return self._send(503, {"ok": False, "error": str(exc)[:200]})
        return self._send(404, {"error": "no such page"})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/mark":
            return self._send(404, {"error": "no such page"})
        if not TOKEN or self.headers.get("X-Probe-Token") != TOKEN:
            return self._send(403, {"error": "a write needs the probe's token"})
        name = (parse_qs(url.query).get("v") or [""])[0][:40]
        if not name:
            return self._send(400, {"error": "say v=NAME"})
        # One transaction, so a marker is in both tables or in neither, even if
        # the app is removed between the two statements.
        with db() as conn, conn.transaction():
            conn.execute("INSERT INTO keyed (v) VALUES (%s)", (name,))
            conn.execute("INSERT INTO unkeyed (v) VALUES (%s)", (name,))
        return self._send(200, {"written": name, **counts()})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    while True:
        try:
            boot()
            break
        except Exception:
            time.sleep(2)  # the database is still starting
    ThreadingHTTPServer(("0.0.0.0", PORT), Probe).serve_forever()
