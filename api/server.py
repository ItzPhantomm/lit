from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiohttp import web

from core.brand import BOT_NAME, OWNER_ID, OWNER_NAME, brand_fingerprint, verify_brand_integrity
from core.updater import RELEASES_PATH, load_releases, publish_release

log = logging.getLogger("lit.api")


def build_app(
    *,
    api_key: str = "",
    releases_path: Path = RELEASES_PATH,
    on_discord_event: Any | None = None,
) -> web.Application:
    app = web.Application()

    async def health(_req: web.Request) -> web.Response:
        releases = load_releases(releases_path)
        return web.json_response(
            {
                "ok": True,
                "bot": BOT_NAME,
                "owner": OWNER_NAME,
                "owner_id": str(OWNER_ID),
                "integrity": verify_brand_integrity(),
                "fingerprint": brand_fingerprint()[:16],
                "latest_version": releases[0]["version"] if releases else "0.0.0",
                "release_count": len(releases),
            }
        )

    async def version(_req: web.Request) -> web.Response:
        releases = load_releases(releases_path)
        if not releases:
            return web.json_response({"error": "No releases found"}, status=404)
        return web.json_response(releases[0])

    async def changelog(_req: web.Request) -> web.Response:
        return web.json_response({"releases": load_releases(releases_path)})

    async def create_release(req: web.Request) -> web.Response:
        if not api_key:
            return web.json_response({"error": "UPDATE_API_KEY not configured"}, status=403)
        auth = req.headers.get("Authorization", "")
        if auth != f"Bearer {api_key}":
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            payload: dict[str, Any] = await req.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        try:
            entry = publish_release(
                payload.get("changelog", ""),
                title=str(payload.get("title") or "Update"),
                bump=str(payload.get("bump") or "patch"),
                files=payload.get("files") if isinstance(payload.get("files"), dict) else None,
                path=releases_path,
            )
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)

        log.info("Published release v%s", entry["version"])
        return web.json_response(entry, status=201)

    async def discord_events(req: web.Request) -> web.Response:
        try:
            body: dict[str, Any] = await req.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        # Discord Webhook PING handshake
        if body.get("type") == 0:
            return web.Response(status=204)
        ev = body.get("event") or {}
        ev_type = ev.get("type")
        ev_data = ev.get("data") or {}
        user_id_raw = (ev_data.get("user") or {}).get("id")
        if on_discord_event and user_id_raw and ev_type in ("APPLICATION_AUTHORIZED", "APPLICATION_DEAUTHORIZED"):
            await on_discord_event(ev_type, int(user_id_raw))
        return web.Response(status=204)

    app.router.add_get("/api/health", health)
    app.router.add_get("/api/version", version)
    app.router.add_get("/api/changelog", changelog)
    app.router.add_post("/api/releases", create_release)
    app.router.add_post("/api/discord-events", discord_events)
    return app


async def start_api_server(
    host: str = "127.0.0.1",
    port: int = 8787,
    *,
    api_key: str = "",
    releases_path: Path = RELEASES_PATH,
    on_discord_event: Any | None = None,
) -> web.AppRunner:
    app = build_app(api_key=api_key, releases_path=releases_path, on_discord_event=on_discord_event)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    return runner


def main() -> None:
    import os

    from dotenv import load_dotenv

    load_dotenv()
    host = os.getenv("UPDATE_API_HOST", "127.0.0.1")
    port = int(os.getenv("UPDATE_API_PORT", "8787"))
    key = os.getenv("UPDATE_API_KEY", "").strip()
    web.run_app(build_app(api_key=key), host=host, port=port)


if __name__ == "__main__":
    main()
