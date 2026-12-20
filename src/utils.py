from starlette.types import Scope


def request_log_fields(scope: Scope) -> dict[str, str | None]:
    """Return correlation fields using the matched route template."""
    state = scope.get("state", {})
    return {
        "request_id": state.get("request_id"),
        "conversation_id": state.get("conversation_id"),
        "method": scope.get("method"),
        "route": getattr(scope.get("route"), "path", None),
    }
