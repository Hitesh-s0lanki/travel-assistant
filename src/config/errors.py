import logging
from uuid import uuid4

from cassandra import OperationTimedOut, Timeout, Unavailable
from cassandra.cluster import NoHostAvailable
from cassandra.connection import ConnectionException
from google.adk.errors._stale_session_error import StaleSessionError
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..utils import request_log_fields

logger = logging.getLogger(__name__)
STORAGE_UNAVAILABLE = (
    ConnectionException,
    NoHostAvailable,
    OperationTimedOut,
    Timeout,
    Unavailable,
)


class APIErrorMiddleware:
    """Correlate HTTP failures and return safe errors before headers are sent."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        status_code = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                if status_code >= 400:
                    level = logging.ERROR if status_code >= 500 else logging.WARNING
                    logger.log(
                        level,
                        "http_request_failed",
                        extra={
                            **request_log_fields(scope),
                            "status_code": status_code,
                        },
                    )
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as error:
            if status_code is not None:
                logger.exception(
                    "http_response_interrupted",
                    extra={
                        **request_log_fields(scope),
                        "status_code": status_code,
                    },
                )
                raise

            if isinstance(error, STORAGE_UNAVAILABLE):
                status_code, detail = (
                    503,
                    "Conversation storage is temporarily unavailable.",
                )
            elif isinstance(error, StaleSessionError):
                status_code, detail = (
                    409,
                    "The conversation changed. Retry your message.",
                )
            else:
                status_code, detail = 500, "Internal server error."

            logger.exception(
                "http_request_failed",
                extra={
                    **request_log_fields(scope),
                    "status_code": status_code,
                },
            )
            response = JSONResponse(
                {"detail": detail},
                status_code=status_code,
                headers={"X-Request-ID": request_id},
            )
            await response(scope, receive, send)
