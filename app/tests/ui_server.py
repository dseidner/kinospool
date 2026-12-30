"""The UI tests never get macOS dialogs, Finder, Spotlight or access to arbitrary input folders."""
import json
from pathlib import Path

from starlette.responses import PlainTextResponse

from .browser_guard import WORK
from osad import server

# This process only serves synthetic tests. Replace the native action even for
# direct API requests, before the browser connects.
server._system_trash = server._trial_trash
editor = server.app


async def app(scope, receive, send):
    async def local_only(message):
        if message["type"] == "http.response.start":
            for key, _ in message.get("headers", []):
                if key.lower() == b"location":
                    raise ValueError("Browser tests forbid redirects")
        await send(message)

    if scope["type"] == "http" and scope["method"] in {"POST", "PUT"}:
        path = scope["path"].rstrip("/")
        if path == "/api/choose-folder" or path.startswith("/api/videos/") or "/year/reveal/" in path:
            return await PlainTextResponse("Disabled in browser tests", 403)(scope, receive, send)
        if path in {"/api/data", "/api/settings"}:
            from starlette.requests import Request
            request = Request(scope, receive)
            body = await request.body()
            doc = json.loads(body)
            paths = [doc["path"]] if path == "/api/data" else doc.get("folders", [])
            allowed = WORK / "ui"
            if any(not Path(p).is_relative_to(allowed) or ".." in Path(p).parts
                   or not Path(p).resolve().is_relative_to(allowed) for p in paths):
                return await PlainTextResponse("Outside test work folder", 403)(scope, receive, send)

            async def replay():
                return {"type": "http.request", "body": body}

            return await editor(scope, replay, local_only)
    return await editor(scope, receive, local_only)
