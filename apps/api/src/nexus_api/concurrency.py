from __future__ import annotations

import re

from nexus_core.config import Settings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_TURN = re.compile(r"^/api/v1/conversations/([^/]+)/messages/stream$")


class AdmissionMiddleware:
    """Reject overload before reading multipart bodies or sending streaming headers.

    A single API owns each data directory. These counters are touched only on its
    event loop and retained through the final response byte / client disconnect.
    """

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.uploads = 0
        self.active = 0
        self.conversations: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        upload = scope["path"] == "/api/v1/documents/upload" and scope["method"] == "POST"
        match = _TURN.fullmatch(scope["path"]) if scope["method"] == "POST" else None
        conversation = match.group(1) if match else None
        if scope["method"] in {"DELETE", "PATCH"}:
            parts = scope["path"].split("/")
            if len(parts) == 5 and parts[3] == "conversations" and parts[4] in self.conversations:
                response = JSONResponse(
                    {
                        "error": {
                            "code": "CONVERSATION_BUSY",
                            "message": "Wait for the current answer.",
                        }
                    },
                    status_code=409,
                    headers={"Retry-After": "1"},
                )
                await response(scope, receive, send)
                return

        async def reject(status: int, code: str, message: str) -> None:
            response = JSONResponse(
                {
                    "error": {
                        "code": code,
                        "message": message,
                        "request_id": scope.get("state", {}).get("request_id"),
                        "run_id": None,
                        "details": {"retryable": status == 429, "retry_after_seconds": 1},
                    }
                },
                status_code=status,
                headers={"Retry-After": "1"},
            )
            await response(scope, receive, send)

        if self.active >= 64:
            await reject(429, "API_BUSY", "The local request limit is reached. Try again shortly.")
            return
        if upload:
            headers = dict(scope["headers"])
            length = headers.get(b"content-length", b"").decode("ascii", errors="ignore")
            if not length.isdecimal():
                await reject(411, "UPLOAD_LENGTH_REQUIRED", "Uploads require Content-Length.")
                return
            if int(length) > self.settings.max_upload_bytes + 65536:
                await reject(413, "FILE_TOO_LARGE", "The upload exceeds the local size limit.")
                return
            if self.uploads >= self.settings.upload_concurrency:
                await reject(429, "UPLOAD_BUSY", "Upload capacity is busy. Try again shortly.")
                return
        if conversation is not None:
            if conversation in self.conversations:
                await reject(
                    409, "CONVERSATION_BUSY", "Wait for the current answer in this conversation."
                )
                return
            if len(self.conversations) >= self.settings.assistant_concurrency:
                await reject(
                    429, "ASSISTANT_BUSY", "Assistant capacity is busy. Try again shortly."
                )
                return
            self.conversations.add(conversation)
        self.active += 1
        self.uploads += int(upload)
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1
            self.uploads -= int(upload)
            if conversation is not None:
                self.conversations.discard(conversation)
