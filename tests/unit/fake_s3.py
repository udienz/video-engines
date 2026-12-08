"""A small in-memory S3 server for the adapter tests: one bucket, path-style, no signature check.

It records what it was sent (the authorization header and the payload hash) so tests can check
the adapter signs and hashes what it uploads.
"""

from __future__ import annotations

import hashlib
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

PAGE = 2  # list results per page, small so continuation is exercised


class FakeS3:
    def __init__(self, bucket: str = "ve") -> None:
        self.bucket = bucket
        self.exists = False
        self.objects: dict[str, bytes] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.fail_with: int | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_: object) -> None:
                pass

            def _reply(self, status: int, body: bytes = b"", head: bool = False) -> None:
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not head:
                    self.wfile.write(body)

            def _route(self) -> tuple[str, dict[str, str]] | None:
                parsed = urllib.parse.urlsplit(self.path)
                head, _, key = parsed.path.lstrip("/").partition("/")
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append((self.command, urllib.parse.unquote(key), headers))
                if "AWS4-HMAC-SHA256" not in headers.get("authorization", ""):
                    self._reply(403)
                    return None
                if outer.fail_with is not None:
                    self._reply(outer.fail_with)
                    return None
                if head != outer.bucket or (not outer.exists and self.command != "PUT"):
                    self._reply(404, head=self.command == "HEAD")
                    return None
                query = dict(urllib.parse.parse_qsl(parsed.query))
                return urllib.parse.unquote(key), query

            def do_PUT(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                parsed = urllib.parse.urlsplit(self.path)
                head, _, key = parsed.path.lstrip("/").partition("/")
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append(("PUT", urllib.parse.unquote(key), headers))
                if "AWS4-HMAC-SHA256" not in headers.get("authorization", ""):
                    return self._reply(403)
                if outer.fail_with is not None:
                    return self._reply(outer.fail_with)
                if head != outer.bucket:
                    return self._reply(404)
                if not key:
                    outer.exists = True
                    return self._reply(200)
                if headers.get("x-amz-content-sha256") != hashlib.sha256(body).hexdigest():
                    return self._reply(400)
                outer.objects[urllib.parse.unquote(key)] = body
                self._reply(200)

            def do_HEAD(self) -> None:
                route = self._route()
                if route is None:
                    return
                key, _ = route
                if not key:
                    return self._reply(200, head=True)
                data = outer.objects.get(key)
                if data is None:
                    return self._reply(404, head=True)
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()

            def do_GET(self) -> None:
                route = self._route()
                if route is None:
                    return
                key, query = route
                if key:
                    data = outer.objects.get(key)
                    return self._reply(404) if data is None else self._reply(200, data)
                self._reply(200, outer._listing(query))

            def do_DELETE(self) -> None:
                route = self._route()
                if route is None:
                    return
                key, _ = route
                if key:
                    outer.objects.pop(key, None)
                self._reply(204)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _listing(self, query: dict[str, str]) -> bytes:
        prefix = query.get("prefix", "")
        delimiter = query.get("delimiter")
        keys = sorted(k for k in self.objects if k.startswith(prefix))
        files: list[str] = []
        prefixes: list[str] = []
        for key in keys:
            rest = key[len(prefix) :]
            if delimiter and delimiter in rest:
                folder = prefix + rest.split(delimiter)[0] + delimiter
                if folder not in prefixes:
                    prefixes.append(folder)
            else:
                files.append(key)
        entries = [(k, False) for k in files] + [(p, True) for p in prefixes]
        start = int(query.get("continuation-token", "0"))
        page = entries[start : start + PAGE]
        more = start + PAGE < len(entries)
        xml = [
            '<?xml version="1.0"?>',
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
        ]
        xml.append(f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>")
        if more:
            xml.append(f"<NextContinuationToken>{start + PAGE}</NextContinuationToken>")
        for name, is_prefix in page:
            if is_prefix:
                xml.append(f"<CommonPrefixes><Prefix>{escape(name)}</Prefix></CommonPrefixes>")
            else:
                xml.append(f"<Contents><Key>{escape(name)}</Key></Contents>")
        xml.append("</ListBucketResult>")
        return "".join(xml).encode()
