"""A small web for the document URL import: registered pages resolve and answer from here.

``web.serve(url, text)`` registers a page. Its host resolves to a public address and the fetch
answers with the page; every other host keeps the real name resolution, so a loopback or private
address is still judged by the server's own check. A URL that is not registered fails to connect.
``web.resolve(host, address)`` makes a host resolve to ``address`` (any string), or fail to resolve
with ``None``. ``serve(..., broken=True)`` breaks the connection after the first chunk of the body.
"""
from __future__ import annotations

import socket
from urllib.parse import urlsplit

import pytest

PUBLIC_ADDRESS = "93.184.216.34"


class _Response:
    def __init__(self, status: int, body: bytes, headers: dict, broken: bool = False):
        from requests.structures import CaseInsensitiveDict

        self.status_code = status
        self.headers = CaseInsensitiveDict(headers)
        self._body = body
        self._broken = broken
        content_type = self.headers.get("content-type") or ""
        self.encoding = content_type.split("charset=", 1)[1].strip() if "charset=" in content_type else None

    def iter_content(self, chunk_size: int = 65536):
        import requests

        for start in range(0, len(self._body), chunk_size):
            yield self._body[start:start + chunk_size]
            if self._broken:
                raise requests.ConnectionError("connection reset while reading")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWeb:
    def __init__(self) -> None:
        self.pages: dict[str, tuple[int, bytes, dict, bool]] = {}
        self.addresses: dict[str, str | None] = {}
        self.requested: list[str] = []

    def serve(self, url: str, text: str = "", *, status: int = 200,
              content_type: str = "text/plain; charset=utf-8", headers: dict | None = None,
              broken: bool = False) -> None:
        self.pages[url] = (status, text.encode("utf-8"), {"content-type": content_type, **(headers or {})}, broken)

    def resolve(self, host: str, address: str | None) -> None:
        self.addresses[host] = address

    def hosts(self) -> set[str]:
        return {urlsplit(url).hostname for url in self.pages}


@pytest.fixture
def web(monkeypatch):
    import requests

    from flowgate.workspace.document.core import url_import

    fake = FakeWeb()
    resolve = url_import.socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        if host in fake.addresses:
            address = fake.addresses[host]
            if address is None:
                raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
            return [(2, 1, 6, "", (address, port))]
        if host in fake.hosts():
            return [(2, 1, 6, "", (PUBLIC_ADDRESS, port))]
        return resolve(host, port, *args, **kwargs)

    def get(session, url, **kwargs):
        fake.requested.append(url)
        if url not in fake.pages:
            raise requests.ConnectionError(f"no page at {url}")
        return _Response(*fake.pages[url])

    monkeypatch.setattr(url_import.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(url_import.requests.Session, "get", get)
    return fake
