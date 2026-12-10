import os
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from api.routes import router
from mapanchor import __version__


DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
DEFAULT_TILE_ATTRIBUTION = "© OpenStreetMap contributors"


@dataclass(frozen=True)
class Settings:
    data_dir: str
    max_upload_bytes: int
    workers: int
    api_key: str | None
    tile_url: str
    tile_attribution: str


def _settings(config=None):
    values = dict(config or {})
    data_dir = (values.get("data_dir") or os.environ.get("MAPANCHOR_DATA_DIR") or
                str(Path.home() / ".local" / "share" / "mapanchor"))
    return Settings(
        data_dir=str(data_dir),
        max_upload_bytes=int(values.get("max_upload_bytes",
                                        os.environ.get("MAPANCHOR_MAX_UPLOAD_BYTES", str(150 * 1024 * 1024)))),
        workers=int(values.get("workers", os.environ.get("MAPANCHOR_WORKERS", "2"))),
        api_key=values.get("api_key", os.environ.get("MAPANCHOR_API_KEY") or None),
        tile_url=str(values.get("tile_url", os.environ.get("MAPANCHOR_TILE_URL", DEFAULT_TILE_URL))).strip(),
        tile_attribution=str(values.get("tile_attribution", os.environ.get("MAPANCHOR_TILE_ATTRIBUTION",
                                                                           DEFAULT_TILE_ATTRIBUTION))).strip(),
    )


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_bytes:
                    response = PlainTextResponse(f"Request body exceeds {self.max_bytes} bytes", status_code=413)
                    await response(scope, receive, send)
                    return
            except ValueError:
                pass
        seen = 0
        overflowed = False
        response_sent = False

        async def limited_receive():
            nonlocal seen, overflowed, response_sent
            if overflowed:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if seen > self.max_bytes:
                    overflowed = True
                    while message.get("more_body"):
                        message = await receive()
                        if message["type"] != "http.request":
                            break
                    if not response_sent:
                        response_sent = True
                        response = PlainTextResponse(f"Request body exceeds {self.max_bytes} bytes", status_code=413)
                        await response(scope, receive, send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            if not response_sent:
                await send(message)

        await self.app(scope, limited_receive, guarded_send)


def create_app(config=None):
    settings = _settings(config)
    if settings.max_upload_bytes < 1 or settings.workers < 1:
        raise RuntimeError("MAPANCHOR_MAX_UPLOAD_BYTES and MAPANCHOR_WORKERS must be positive")

    @asynccontextmanager
    async def lifespan(app):
        Path(settings.data_dir).expanduser().mkdir(parents=True, exist_ok=True)
        yield

    app = FastAPI(title="mapanchor", description="Georeference historical maps from their place-name labels",
                  version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.slots = threading.BoundedSemaphore(settings.workers)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_upload_bytes + (1 << 20))
    app.include_router(router)
    return app


app = create_app()
