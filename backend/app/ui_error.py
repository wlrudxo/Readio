"""Keep legacy FastAPI detail intact while exposing a translatable Studio message."""

from fastapi import HTTPException


class UiError(HTTPException):
    def __init__(self, status_code: int, detail: str, code: str, *params: object):
        super().__init__(status_code, detail)
        self.ui = {"code": code, "params": [str(value) for value in params]}


def error_message(exc: HTTPException) -> dict:
    if isinstance(exc, UiError):
        return {"ui": exc.ui}
    if isinstance(exc.detail, dict) and "ui" in exc.detail:
        return {"ui": exc.detail["ui"]}
    return {}
