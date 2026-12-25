"""Pure-Python AirPlay 2 active-session probe (no Home Assistant imports).

Queries an AirPlay 2 receiver's local RTSP ``/info`` endpoint (default port
7000) and inspects bit ``0x800`` of ``statusFlags``, which flips on when an
AirPlay streaming session is active (e.g. AirPort Express 2nd Gen running
firmware 7.8+ / AirPlay 2).
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import plistlib

_LOGGER = logging.getLogger(__name__)

AIRPLAY_ACTIVE_FLAG = 0x800
DEFAULT_AIRPLAY_PORT = 7000
DEFAULT_AIRPLAY_TIMEOUT_S = 2.5
_RTSP_INFO_REQUEST = b"GET /info RTSP/1.0\r\nCSeq: 1\r\n\r\n"


def parse_airplay_host(
    raw: str, default_port: int = DEFAULT_AIRPLAY_PORT
) -> tuple[str, int]:
    """Parse ``host``, ``host:port``, ``[ipv6]:port``, or URL into ``(host, port)``."""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("empty AirPlay host")
    for scheme in ("http://", "https://", "rtsp://"):
        if text.lower().startswith(scheme):
            text = text[len(scheme) :]
            break
    text = text.split("/", 1)[0].strip()
    if not text:
        raise ValueError("empty AirPlay host")

    port = default_port
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            raise ValueError("unclosed IPv6 bracket")
        host = text[1:end].strip()
        rest = text[end + 1 :].strip()
        if rest:
            if not rest.startswith(":"):
                raise ValueError("invalid host:port syntax")
            port = int(rest[1:])
    elif text.count(":") == 1:
        host_part, port_part = text.rsplit(":", 1)
        host = host_part.strip()
        port = int(port_part)
    else:
        host = text

    if not host or any(ch.isspace() for ch in host):
        raise ValueError("invalid AirPlay host")
    if not (1 <= port <= 65535):
        raise ValueError("port out of range")
    return host, port


def preferred_address(addresses: list[str]) -> str:
    """Return the first address that is not link-local, or else the first one."""
    for address in addresses:
        if not ipaddress.ip_address(address).is_link_local:
            return address
    return addresses[0]


async def _fetch_info_plist(host: str, port: int) -> dict | None:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(_RTSP_INFO_REQUEST)
        await writer.drain()
        header_bytes = await reader.readuntil(b"\r\n\r\n")
        header_lines = header_bytes.decode("latin-1", errors="ignore").splitlines()
        if not header_lines or " 200 " not in header_lines[0]:
            return None
        content_length = 0
        for line in header_lines[1:]:
            if line.lower().startswith("content-length:"):
                content_length = int(line.split(":", 1)[1].strip())
                break
        if content_length > 0:
            body = await reader.readexactly(content_length)
        else:
            body = await reader.read(65536)
        if not body:
            return None
        parsed = plistlib.loads(body)
        return parsed if isinstance(parsed, dict) else None
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def probe_airplay_active(
    host: str,
    port: int = DEFAULT_AIRPLAY_PORT,
    timeout: float = DEFAULT_AIRPLAY_TIMEOUT_S,
) -> bool | None:
    """Return True if AirPlay session flag 0x800 is set, False if idle, None on error."""
    try:
        info = await asyncio.wait_for(_fetch_info_plist(host, port), timeout=timeout)
    except (
        OSError,
        TimeoutError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
        plistlib.InvalidFileException,
        ValueError,
    ) as err:
        _LOGGER.debug("AirPlay probe failed for %s:%s: %s", host, port, err)
        return None
    if info is None:
        return None
    try:
        flags = int(info.get("statusFlags", 0))
    except (TypeError, ValueError):
        return None
    return bool(flags & AIRPLAY_ACTIVE_FLAG)
