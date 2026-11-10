import json


_REQUEST_BODY_LIMITS = {
    "/api/payer-preidr/documents/analyze": 11 * 1024 * 1024,
    "/api/payer-preidr/workflows/run": 11 * 1024 * 1024,
    "/api/payer-preidr/disputes/intake": 256 * 1024,
    "/api/payer-preidr/reconciliation/run": 11 * 1024 * 1024,
    "/api/payer-preidr/validation/run": 11 * 1024 * 1024,
    "/api/payer-preidr/validation/validate": 11 * 1024 * 1024,
}


class UploadRequestLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        max_request_bytes = _REQUEST_BODY_LIMITS.get(scope.get("path"))
        if scope["type"] != "http" or max_request_bytes is None:
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                if int(content_length) > max_request_bytes:
                    await self._reject(send)
                    return
            except ValueError:
                await self._reject(send)
                return

        received_bytes = 0

        async def limited_receive():
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > max_request_bytes:
                    raise _UploadRequestTooLarge
            return message

        response_started = False

        async def track_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, track_send)
        except _UploadRequestTooLarge:
            if not response_started:
                await self._reject(send)

    @staticmethod
    async def _reject(send):
        body = json.dumps({"detail": "Request body exceeds the supported size."}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


class _UploadRequestTooLarge(Exception):
    pass
