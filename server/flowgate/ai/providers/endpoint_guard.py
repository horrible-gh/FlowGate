"""Endpoint guard of a personal local API connection (F130).

A user's own API connection whose ``exec_location`` is ``local`` is called by this server,
at the address its owner typed. So that such an address cannot reach this server's own
ports or the internal network, the connection may only talk to public addresses:

* saving it (``account.settings.ai.service``) refuses a base URL whose host is a loopback,
  private, link-local or otherwise non-public address (``localhost`` included), and
* every call (``api._http_post_json(public_only=True)``) resolves the host again and
  connects only to the addresses it just checked, so a name that later resolves inward
  (DNS rebinding) is refused too. Redirects and environment proxies are not followed.

System AI and remote API connections are not guarded: an administrator types the former,
and the latter is called from its Agent PC, not from this server.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Optional
from urllib.parse import urlsplit

# Validation reason of a refused base URL (field api_base_url).
REASON_PRIVATE = "private_address"
# Run / probe failure code (never carries the address).
CODE_BLOCKED = "api_base_url_blocked"


class BlockedAddressError(OSError):
    """The endpoint host is (or resolves to) an address outside the public internet."""

    def __init__(self) -> None:
        super().__init__(f"{CODE_BLOCKED}: the API address is not a public internet address")


def _public_ip(text: str) -> bool:
    try:
        address = ipaddress.ip_address(str(text).strip("[]").split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return bool(address.is_global) and not address.is_multicast


def host_blocked(host: Optional[str]) -> bool:
    """A host that needs no lookup to refuse: empty, ``localhost`` or a non-public IP literal."""
    name = (host or "").strip().rstrip(".").lower()
    if not name:
        return True
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name.strip("[]").split("%", 1)[0])
    except ValueError:
        return False
    return not _public_ip(name)


def resolve_public(host: str, port: int) -> list:
    """``getaddrinfo`` of host, all public; BlockedAddressError otherwise (lookup errors pass)."""
    if host_blocked(host):
        raise BlockedAddressError()
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise socket.gaierror(socket.EAI_NONAME, "no address")
    if any(not _public_ip(info[4][0]) for info in infos):
        raise BlockedAddressError()
    return infos


def url_blocked(url: Optional[str]) -> bool:
    """Save-time check of a base URL. A host that cannot be looked up right now is not
    refused here (the call itself then fails as an address error and is guarded again)."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return True
    if host_blocked(parts.hostname):
        return True
    try:
        resolve_public(parts.hostname, port)
    except BlockedAddressError:
        return True
    except OSError:
        return False
    return False


def create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None,
                      *args, **kwargs):
    """``socket.create_connection`` that connects only to the public addresses it checked."""
    host, port = address[0], address[1]
    last: Optional[OSError] = None
    for family, socktype, proto, _canon, sockaddr in resolve_public(host, port):
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last = exc
            if sock is not None:
                sock.close()
    raise last if last is not None else OSError("no address to connect to")
