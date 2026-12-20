from __future__ import annotations

from typing import Any

import aiohttp


class HttpClient:
    """Shared async HTTP client with connection pooling and safe defaults."""

    def __init__(self, timeout_sec: float = 20.0) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout_sec)
        self._session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=100, ttl_dns_cache=300)
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=self._timeout,
                headers={"User-Agent": "lit/1.0 (+https://discord.com)"},
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            raise RuntimeError("HttpClient is not started")
        return self._session

    async def get_json(
        self, url: str, *, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        async with self.session.get(url, headers=headers, params=params) as resp:
            data = await resp.json(content_type=None)
            return resp.status, data

    async def post_json(
        self, url: str, payload: dict[str, Any], *, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        async with self.session.post(url, json=payload, headers=headers) as resp:
            data = await resp.json(content_type=None)
            return resp.status, data

    async def get_bytes(self, url: str, max_bytes: int = 10 * 1024 * 1024) -> bytes:
        async with self.session.get(url) as resp:
            resp.raise_for_status()
            buf = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise ValueError(f"Response exceeded {max_bytes} bytes")
            return bytes(buf)

    async def unshorten(self, url: str, max_hops: int = 10) -> list[str]:
        """Follow HTTP redirects without downloading response bodies."""
        chain = [url]
        current = url
        for _ in range(max_hops):
            async with self.session.get(current, allow_redirects=False) as resp:
                loc = resp.headers.get("Location")
                if not loc or resp.status not in (301, 302, 303, 307, 308):
                    break
                if loc.startswith("/"):
                    loc = str(resp.url.origin()) + loc
                chain.append(loc)
                current = loc
        return chain
